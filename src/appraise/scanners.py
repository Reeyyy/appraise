"""Security checks by established scanners: gitleaks for secrets, osv-scanner for vulnerabilities.

Appraise downloads both itself (see tools.py). When one can't be had, its
criterion is not assessed and the reason says why. Secret values are redacted by
gitleaks itself and never read here: a finding names only the kind of secret,
its file and line.
"""

import json
import subprocess
from collections.abc import Callable, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

from appraise import tools
from appraise.inventory import Repo
from appraise.model import Assessment, NotAssessed, Severity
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
    """Secrets in the current files, and secrets left only in git history."""
    criterion = "security.secrets"
    findings = []
    seen = set()
    for leak in _gitleaks(repo, gitleaks, "dir"):
        path = _relative(repo.root, leak["File"])
        if path not in repo.paths:
            continue  # ignored or vendored, so never committed
        seen.add(_identity(path, leak))
        message = f"{leak['Description']} in current code; remove it and rotate it"
        findings.append(
            rubric.penalties["secret_in_code"].finding(
                criterion, message, file=path, line=leak["StartLine"], effort="small"
            )
        )
    in_code = len(findings)
    # History is read only for a whole repository: in a subfolder, gitleaks would read every
    # folder's history, with paths that don't match this folder's.
    whole = repo.is_git and (repo.root / ".git").exists()
    for leak in _gitleaks(repo, gitleaks, "git") if whole else []:
        path = _relative(repo.root, leak["File"])
        if (key := _identity(path, leak)) not in seen:
            seen.add(key)
            message = f"{leak['Description']} in git history; rotate it"
            findings.append(
                rubric.penalties["secret_in_history"].finding(
                    criterion, message, file=path, line=leak["StartLine"]
                )
            )
    summary = f"Secrets in current code: {in_code}; only in history: {len(findings) - in_code}"
    return Assessment(criterion, "measured", summary, tuple(findings))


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
    findings, packages = [], 0
    for result in json.loads(scanned.stdout).get("results") or []:
        source = _relative(repo.root, result["source"]["path"])
        for package in result.get("packages") or []:
            packages += bool(package.get("groups"))  # osv-scanner lists vulnerable packages
            name = f"{package['package']['name']} {package['package'].get('version', '')}".strip()
            for group in package.get("groups") or []:
                severity = _severity(group.get("max_severity", ""))
                penalty = rubric.severity_penalty(severity)
                if severity == "critical":
                    penalty = replace(penalty, cap="critical_vulnerability")
                message = (
                    f"{name} has a {severity} vulnerability ({', '.join(group['ids'])}); upgrade it"
                )
                findings.append(penalty.finding(criterion, message, file=source, effort="small"))
    summary = f"Vulnerable packages: {packages}; known vulnerabilities: {len(findings)}"
    return Assessment(criterion, "measured", summary, tuple(findings))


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
