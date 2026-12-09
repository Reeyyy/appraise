"""Security checks by established scanners: gitleaks for secrets, osv-scanner for vulnerabilities.

Appraise downloads both itself (see tools.py). When one can't be had, its
criterion is not assessed and the reason says why. Secret values are redacted by
gitleaks itself and never read here: a finding names only the kind of secret,
its file and line.

A secret in tests, examples or docs is most likely a sample, so it costs little and caps
nothing; dependencies those folders declare aren't the repository's own.
"""

import json
import subprocess
from collections.abc import Callable, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

from appraise import tools
from appraise.inventory import Repo, is_aside
from appraise.model import Assessment, Finding, NotAssessed, Severity
from appraise.rubric import Rubric

TIMEOUT_SECONDS = 600
NOTHING_TO_SCAN = 128
"""osv-scanner's exit code when a repository has no packages."""

CVSS_SEVERITIES: tuple[tuple[float, Severity], ...] = (
    (9.0, "critical"),
    (7.0, "high"),
    (4.0, "medium"),
    (0.0, "low"),
)
"""The lowest CVSS score for each severity. Without a score, a vulnerability counts as medium."""
SAMPLE = "in tests, examples or docs; make sure it's only a sample"
LISTED_IDS = 3
"""How many of a package's vulnerabilities a finding names."""


class ScannerError(Exception):
    """A scanner failed to run or returned something unreadable."""


type Check = Callable[[Repo, Rubric, Path], Assessment | None]


def scan_secrets(repo: Repo, rubric: Rubric) -> Assessment | NotAssessed | None:
    """Secrets in the code and its history, or why gitleaks couldn't look."""
    return _scanner("gitleaks", "security.secrets", check_secrets, repo, rubric)


def scan_vulnerabilities(repo: Repo, rubric: Rubric) -> Assessment | NotAssessed | None:
    """Vulnerable dependencies, or why osv-scanner couldn't look. None without any packages."""
    return _scanner(
        "osv-scanner", "security.vulnerable_dependencies", check_vulnerabilities, repo, rubric
    )


def _scanner(
    tool: str, criterion: str, check: Check, repo: Repo, rubric: Rubric
) -> Assessment | NotAssessed | None:
    try:
        program = tools.locate(tools.load_tools()[tool])
    except tools.ToolMissingError as error:
        return NotAssessed(criterion, str(error), f"Connect to the internet, or install {tool}")
    try:
        return check(repo, rubric, program)
    except ScannerError as error:
        return NotAssessed(criterion, f"{tool} failed: {error}")
    except (ValueError, KeyError, TypeError, AttributeError):
        return NotAssessed(criterion, f"{tool} gave output Appraise couldn't read")


def check_secrets(repo: Repo, rubric: Rubric, gitleaks: Path) -> Assessment:
    """Secrets in the current files, secrets left only in git history, and likely samples."""
    criterion = "security.secrets"
    in_code: list[Finding] = []
    in_history: list[Finding] = []
    samples: list[Finding] = []
    seen = set()
    for leak in _gitleaks(repo, gitleaks, "dir"):
        path = _relative(repo.root, leak["File"])
        if path not in repo.paths:
            continue  # ignored or vendored, so never committed
        seen.add(_identity(path, leak))
        if is_aside(path):
            samples.append(_sample(rubric, criterion, path, leak))
            continue
        message = f"{leak['Description']} in current code; remove it and rotate it"
        in_code.append(
            rubric.penalties["secret_in_code"].finding(
                criterion, message, file=path, line=leak["StartLine"], effort="small"
            )
        )
    # History is read only for a whole repository: in a subfolder, gitleaks would read every
    # folder's history, with paths that don't match this folder's.
    whole = repo.is_git and (repo.root / ".git").exists()
    for leak in _gitleaks(repo, gitleaks, "git") if whole else []:
        path = _relative(repo.root, leak["File"])
        if (key := _identity(path, leak)) in seen:
            continue
        seen.add(key)
        if is_aside(path):
            samples.append(_sample(rubric, criterion, path, leak))
            continue
        message = f"{leak['Description']} in git history; rotate it"
        in_history.append(
            rubric.penalties["secret_in_history"].finding(
                criterion, message, file=path, line=leak["StartLine"]
            )
        )
    summary = (
        f"Secrets in current code: {len(in_code)}; only in history: {len(in_history)}; "
        f"likely samples: {len(samples)}"
    )
    return Assessment(criterion, "measured", summary, (*in_code, *in_history, *samples))


def check_vulnerabilities(repo: Repo, rubric: Rubric, osv_scanner: Path) -> Assessment | None:
    """Dependencies with known vulnerabilities, from lockfiles and manifests."""
    criterion = "security.vulnerable_dependencies"
    scanned = run(
        [str(osv_scanner), "scan", "source", "-r", "--format", "json", "."],
        repo.root,
        ok=(0, 1, NOTHING_TO_SCAN),
    )
    if scanned.returncode == NOTHING_TO_SCAN:
        return None
    findings, packages, known = [], 0, 0
    for result in json.loads(scanned.stdout).get("results") or []:
        source = _relative(repo.root, result["source"]["path"])
        if is_aside(source):
            continue
        for package in result.get("packages") or []:
            if groups := package.get("groups") or []:  # osv-scanner lists vulnerable packages
                packages += 1
                known += len(groups)
                findings.append(_vulnerable(rubric, criterion, source, package["package"], groups))
    summary = f"Vulnerable packages: {packages}; known vulnerabilities: {known}"
    return Assessment(criterion, "measured", summary, tuple(findings))


def _sample(rubric: Rubric, criterion: str, path: str, leak: dict[str, Any]) -> Finding:
    message = f"{leak['Description']} {SAMPLE}"
    return rubric.penalties["sample_secret"].finding(
        criterion, message, file=path, line=leak["StartLine"], effort="small"
    )


def _vulnerable(
    rubric: Rubric,
    criterion: str,
    source: str,
    package: dict[str, Any],
    groups: list[dict[str, Any]],
) -> Finding:
    """One finding per package: a single upgrade fixes all its vulnerabilities."""
    name = f"{package['name']} {package.get('version', '')}".strip()
    severities = [_severity(group.get("max_severity", "")) for group in groups]
    severity = min(severities, key=[name for _, name in CVSS_SEVERITIES].index)
    penalty = rubric.severity_penalty(severity)
    if severity == "critical":
        penalty = replace(penalty, cap="critical_vulnerability")
    ids = [group["ids"][0] for group in groups]
    named = ", ".join(ids[:LISTED_IDS]) + (
        f" and {len(ids) - LISTED_IDS} more" if len(ids) > LISTED_IDS else ""
    )
    if len(groups) == 1:
        found = f"a {severity} vulnerability ({', '.join(groups[0]['ids'])})"
    else:
        found = f"{len(groups)} vulnerabilities, the worst {severity} ({named})"
    return penalty.finding(
        criterion, f"{name} has {found}; upgrade it", file=source, effort="small"
    )


def _gitleaks(repo: Repo, gitleaks: Path, mode: str) -> list[dict[str, Any]]:
    args = [str(gitleaks), mode, ".", "--report-format", "json", "--report-path", "-"]
    output = run([*args, "--redact", "--exit-code", "0", "--no-banner"], repo.root, ok=(0,))
    leaks: list[dict[str, Any]] = json.loads(output.stdout) or []
    return leaks


def _identity(path: str, leak: dict[str, Any]) -> tuple[str, str, float | None]:
    """Tells secrets apart without their values: the same secret has the same entropy."""
    return path, leak["Description"], leak.get("Entropy")


def run(args: Sequence[str], root: Path, ok: tuple[int, ...]) -> subprocess.CompletedProcess[str]:
    """Run a scanner, raising ScannerError unless it ends with one of the ``ok`` exit codes."""
    try:
        result = subprocess.run(  # noqa: S603  # fixed scanner commands
            args,
            cwd=root,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ScannerError(str(error)) from error
    if result.returncode not in ok:
        detail = (result.stderr.strip().splitlines() or [f"exit code {result.returncode}"])[-1]
        raise ScannerError(detail)
    return result


def _severity(cvss: str) -> Severity:
    score = float(cvss) if cvss else 5.0
    return next(name for minimum, name in CVSS_SEVERITIES if score >= minimum)


def _relative(root: Path, path: str) -> str:
    """A scanner's path as a repository path with forward slashes."""
    full = Path(path)
    return (full.relative_to(root) if full.is_absolute() else full).as_posix()
