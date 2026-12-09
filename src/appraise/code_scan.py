"""Unsafe code, injection and unsafe configuration, found by opengrep's community rules.

Only rules that report a likely vulnerability with medium or high confidence
count, plus two kinds whose low-confidence hints are nearly always real:
disabled certificate checks and unsafe deserialisation. That keeps findings
precise; anything subtler is left to the agent's judgement. Several rules often
flag the same line for the same weakness, so each line and weakness counts once.
Tests, examples and docs are skipped: their shortcuts don't ship.
"""

import json
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from appraise import tools
from appraise.inventory import Repo, is_aside
from appraise.model import Assessment, Finding, NotAssessed, Severity
from appraise.rubric import Rubric
from appraise.scanners import ScannerError, run

CRITERIA = ("security.static_analysis", "security.injection", "security.configuration")

RULE_FOLDERS: Mapping[str, tuple[str, ...]] = {
    "C": ("c",),
    "C#": ("csharp",),
    "C++": ("c",),
    "Elixir": ("elixir",),
    "Go": ("go",),
    "Java": ("java",),
    "JavaScript": ("javascript",),
    "Kotlin": ("kotlin",),
    "OCaml": ("ocaml",),
    "PHP": ("php",),
    "Python": ("python",),
    "Ruby": ("ruby",),
    "Rust": ("rust",),
    "Scala": ("scala",),
    "Shell": ("bash",),
    "Swift": ("swift",),
    "Terraform": ("terraform",),
    "TypeScript": ("typescript", "javascript"),
}
"""The rule folders for each language Appraise recognises; JavaScript rules cover TypeScript too."""

INJECTION = frozenset(
    {22, 23, 73, 77, 78, 79, 88, 89, 90, 91, 94, 95, 98, 601, 611, 643, 917, 918, 943, 1336}
)
CONFIGURATION = frozenset({16, 209, 215, 352, 489, 614, 668, 693, 942, 1004, 1275})
ALWAYS_KEPT = frozenset({295, 502})
"""Disabled certificate checks and unsafe deserialisation, kept even as low-confidence hints."""

SEVERITIES: Mapping[str, Severity] = {"ERROR": "high", "WARNING": "medium", "INFO": "low"}
NAMES = {
    "security.static_analysis": "unsafe code",
    "security.injection": "injection risks",
    "security.configuration": "unsafe settings",
}
_CWE = re.compile(r"CWE-(\d+)")


def check_code(repo: Repo, rubric: Rubric) -> list[Assessment | NotAssessed]:
    """Assess the three criteria, or say why they couldn't be. Empty when no language has rules."""
    languages = sorted({f.language for f in repo.code if f.language and f.language in RULE_FOLDERS})
    if not languages:
        return []
    try:
        pinned = tools.load_tools()
        opengrep, rules = tools.locate(pinned["opengrep"]), tools.locate(pinned["opengrep-rules"])
    except tools.ToolMissingError as error:
        return [
            NotAssessed(c, str(error), "Connect to the internet and scan again") for c in CRITERIA
        ]
    folders = sorted({folder for language in languages for folder in RULE_FOLDERS[language]})
    try:
        results = _opengrep(repo, opengrep, [rules / folder for folder in folders])
    except ScannerError as error:
        return [NotAssessed(c, f"opengrep failed: {error}") for c in CRITERIA]
    except (ValueError, KeyError, TypeError):
        return [NotAssessed(c, "opengrep gave output Appraise couldn't read") for c in CRITERIA]

    findings = _findings(repo, rubric, results)
    covered = ", ".join(languages)
    return [
        Assessment(
            criterion,
            "measured",
            _summary(criterion, findings[criterion], covered),
            tuple(findings[criterion]),
        )
        for criterion in CRITERIA
    ]


def _opengrep(repo: Repo, opengrep: Path, configs: Sequence[Path]) -> list[dict[str, Any]]:
    args = [str(opengrep), "scan", "--json", "--quiet", "--disable-version-check"]
    for config in configs:
        args += ["--config", str(config)]
    output = run([*args, "."], repo.root, ok=(0, 1))
    results: list[dict[str, Any]] = json.loads(output.stdout)["results"]
    return results


def _findings(
    repo: Repo, rubric: Rubric, results: list[dict[str, Any]]
) -> dict[str, list[Finding]]:
    by_criterion: dict[str, list[Finding]] = {criterion: [] for criterion in CRITERIA}
    seen = set()
    for result in results:
        path = Path(result["path"]).as_posix().removeprefix("./")
        metadata = result["extra"].get("metadata") or {}
        cwe = _cwe(metadata.get("cwe"))
        if path not in repo.paths or is_aside(path) or not _kept(metadata, cwe):
            continue
        line = result["start"]["line"]
        if (path, line, cwe) in seen:
            continue
        seen.add((path, line, cwe))
        criterion = _criterion(result["check_id"], cwe)
        severity = SEVERITIES.get(result["extra"].get("severity", ""), "medium")
        message = _message(result["extra"].get("message", ""), metadata.get("cwe"))
        by_criterion[criterion].append(
            rubric.severity_penalty(severity).finding(
                criterion, message, file=path, line=line, effort="small"
            )
        )
    return by_criterion


def _kept(metadata: Mapping[str, Any], cwe: int | None) -> bool:
    if metadata.get("category") != "security":
        return False
    confident = str(metadata.get("confidence", "")).upper() in {"MEDIUM", "HIGH"}
    return ("vuln" in (metadata.get("subcategory") or []) and confident) or cwe in ALWAYS_KEPT


def _cwe(value: object) -> int | None:
    text = value[0] if isinstance(value, list) and value else value
    match = _CWE.search(text) if isinstance(text, str) else None
    return int(match.group(1)) if match else None


def _criterion(rule: str, cwe: int | None) -> str:
    if cwe in INJECTION or "sql" in rule.lower():
        return "security.injection"
    if cwe in CONFIGURATION:
        return "security.configuration"
    return "security.static_analysis"


def _message(text: str, cwe: object) -> str:
    """The rule's first sentence, which names the problem, with its weakness."""
    first = re.split(r"(?<=[.!?])\s", " ".join(text.split()), maxsplit=1)[0].rstrip(".")
    weakness = _CWE.search(cwe[0] if isinstance(cwe, list) and cwe else str(cwe or ""))
    return f"{first} ({weakness.group(0)})" if weakness else first


def _summary(criterion: str, findings: list[Finding], covered: str) -> str:
    files = len({finding.file for finding in findings})
    if not findings:
        return f"No {NAMES[criterion]} found by opengrep's rules for {covered}"
    return f"{len(findings)} {NAMES[criterion]} in {files} file{'s' if files != 1 else ''}"
