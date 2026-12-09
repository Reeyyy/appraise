import json
import subprocess
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest

from appraise import code_scan, tools
from appraise.inventory import Repo
from appraise.model import Assessment, NotAssessed
from appraise.rubric import load_rubric

type MakeRepo = Callable[[Mapping[str, str]], Repo]

RUBRIC = load_rubric()
CODE = {
    "app.py": "x = 1\n",
    "web.ts": "x\n",
    "tests/test_app.py": "x = 1\n",
    "examples/app.py": "x = 1\n",
    "docs/conf.py": "x = 1\n",
}


def result(
    path: str = "app.py",
    line: int = 3,
    cwe: object = "CWE-78: OS Command Injection",
    rule: str = "python.lang.security.dangerous-subprocess",
    severity: str = "ERROR",
    **metadata: object,
) -> dict[str, Any]:
    meta: dict[str, object] = {
        "category": "security",
        "subcategory": ["vuln"],
        "confidence": "HIGH",
        "cwe": [cwe],
    }
    meta.update(metadata)
    return {
        "check_id": rule,
        "path": path,
        "start": {"line": line},
        "extra": {
            "severity": severity,
            "message": "Detected user input in a call. Validate it first.",
            "metadata": meta,
        },
    }


@pytest.fixture
def opengrep(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """Fake opengrep finding nothing; returns the commands it was run with."""
    commands: list[list[str]] = []
    monkeypatch.setattr(tools, "locate", lambda tool: Path("cache") / tool.name)
    respond(monkeypatch, commands, 1, json.dumps({"results": []}))
    return commands


def respond(
    monkeypatch: pytest.MonkeyPatch, commands: list[list[str]], code: int, stdout: str
) -> None:
    real = subprocess.run

    def run(args: Sequence[str], **options: Any) -> subprocess.CompletedProcess[str]:
        if args[0] == "git":
            return real(args, **options)
        commands.append(list(args))
        return subprocess.CompletedProcess(args, code, stdout, "error: rules broke\n")

    monkeypatch.setattr("subprocess.run", run)


def assessed(outcomes: list[Assessment | NotAssessed]) -> dict[str, Assessment]:
    return {o.criterion: o for o in outcomes if isinstance(o, Assessment)}


def test_a_repository_without_supported_code_is_left_to_the_agent(
    make_repo: MakeRepo, opengrep: list[list[str]]
) -> None:
    assert code_scan.check_code(make_repo({"README.md": "# Hi\n"}), RUBRIC) == []
    assert opengrep == []


def test_each_language_gets_its_own_rules_and_clean_code_says_so(
    make_repo: MakeRepo, opengrep: list[list[str]]
) -> None:
    outcomes = code_scan.check_code(make_repo(CODE), RUBRIC)

    (command,) = opengrep
    rules = Path("cache") / "opengrep-rules"
    configs = [command[i + 1] for i, arg in enumerate(command) if arg == "--config"]
    assert configs == [str(rules / name) for name in ("javascript", "python", "typescript")]
    assert command[0] == str(Path("cache") / "opengrep")
    assert [o.summary for o in assessed(outcomes).values()] == [
        "No unsafe code found by opengrep's rules for Python, TypeScript",
        "No injection risks found by opengrep's rules for Python, TypeScript",
        "No unsafe settings found by opengrep's rules for Python, TypeScript",
    ]


def test_findings_are_sorted_into_the_three_criteria(
    make_repo: MakeRepo, opengrep: list[list[str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    results = [
        result(),
        result("./web.ts", 2, "CWE-704", rule="js.sqli.manual-sql-string"),
        result(line=9, cwe="CWE-489: Debug", severity="WARNING"),
        result(line=12, cwe="CWE-327", severity="INFO"),
        result("web.ts", 5, "CWE-502", severity="WEIRD", subcategory=["audit"], confidence="LOW"),
    ]
    respond(monkeypatch, opengrep, 1, json.dumps({"results": results}))

    found = assessed(code_scan.check_code(make_repo(CODE), RUBRIC))

    injection = found["security.injection"]
    assert injection.summary == "2 injection risks in 2 files"
    assert [(f.file, f.line, f.severity) for f in injection.findings] == [
        ("app.py", 3, "high"), ("web.ts", 2, "high"),
    ]  # fmt: skip
    assert injection.findings[0].message == "Detected user input in a call (CWE-78)"
    (setting,) = found["security.configuration"].findings
    assert (setting.line, setting.severity) == (9, "medium")
    unsafe = found["security.static_analysis"]
    assert unsafe.summary == "2 unsafe code in 2 files"
    assert [(f.line, f.severity) for f in unsafe.findings] == [(12, "low"), (5, "medium")]


@pytest.mark.parametrize(
    "noise",
    [result(category="best-practice"), result(confidence="LOW"), result(subcategory=["audit"]),
     result(subcategory=None), result("tests/test_app.py"), result("vendor/lib.py"),
     result("examples/app.py"), result("docs/conf.py")],
)  # fmt: skip
def test_hints_tests_examples_docs_and_files_outside_the_repository_are_ignored(
    make_repo: MakeRepo,
    opengrep: list[list[str]],
    monkeypatch: pytest.MonkeyPatch,
    noise: dict[str, Any],
) -> None:
    respond(monkeypatch, opengrep, 1, json.dumps({"results": [noise]}))

    found = assessed(code_scan.check_code(make_repo(CODE), RUBRIC))

    assert all(not a.findings for a in found.values())


def test_a_line_flagged_by_several_rules_counts_once(
    make_repo: MakeRepo, opengrep: list[list[str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    same = [result(rule="a"), result(rule="b"), result(line=4, cwe="CWE-78")]
    respond(monkeypatch, opengrep, 1, json.dumps({"results": same}))

    found = assessed(code_scan.check_code(make_repo(CODE), RUBRIC))

    assert found["security.injection"].summary == "2 injection risks in 1 file"


def test_a_finding_without_a_weakness_keeps_the_rule_message(
    make_repo: MakeRepo, opengrep: list[list[str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    bare = result(cwe="no number here")
    respond(monkeypatch, opengrep, 1, json.dumps({"results": [bare]}))

    found = assessed(code_scan.check_code(make_repo(CODE), RUBRIC))

    (finding,) = found["security.static_analysis"].findings
    assert finding.message == "Detected user input in a call"


@pytest.mark.parametrize(
    "case",
    [(2, "", "opengrep failed: error: rules broke"),
     (0, "not json", "opengrep gave output Appraise couldn't read"),
     (0, "{}", "opengrep gave output Appraise couldn't read")],
)  # fmt: skip
def test_a_failed_scan_says_why_for_every_criterion(
    make_repo: MakeRepo,
    opengrep: list[list[str]],
    monkeypatch: pytest.MonkeyPatch,
    case: tuple[int, str, str],
) -> None:
    code, stdout, reason = case
    respond(monkeypatch, opengrep, code, stdout)

    outcomes = code_scan.check_code(make_repo(CODE), RUBRIC)

    assert outcomes == [NotAssessed(c, reason) for c in code_scan.CRITERIA]


def test_without_opengrep_the_criteria_wait_for_a_connection(make_repo: MakeRepo) -> None:
    outcomes = code_scan.check_code(make_repo(CODE), RUBRIC)

    assert [(o.criterion, o.fix) for o in outcomes if isinstance(o, NotAssessed)] == [
        (c, "Connect to the internet and scan again") for c in code_scan.CRITERIA
    ]
