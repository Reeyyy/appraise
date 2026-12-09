import json
import subprocess
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest

from appraise import scanners, tools
from appraise.inventory import Repo
from appraise.model import Assessment, NotAssessed
from appraise.rubric import load_rubric

type MakeRepo = Callable[[Mapping[str, str]], Repo]

RUBRIC = load_rubric()
GITLEAKS, OSV_SCANNER = Path("gitleaks"), Path("osv-scanner")


def leak(
    file: str, line: int = 3, kind: str = "AWS access token", entropy: float = 4.5
) -> dict[str, Any]:
    return {
        "File": file,
        "StartLine": line,
        "Description": kind,
        "Secret": "REDACTED",
        "Entropy": entropy,
    }


def osv(*packages: dict[str, Any], source: str = "uv.lock") -> str:
    return json.dumps({"results": [{"source": {"path": source}, "packages": list(packages)}]})


def package(name: str, *max_severities: str) -> dict[str, Any]:
    groups = [{"ids": [f"GHSA-{i}"], "max_severity": s} for i, s in enumerate(max_severities)]
    return {"package": {"name": name, "version": "1.0"}, "groups": groups}


@pytest.fixture
def tools_output(monkeypatch: pytest.MonkeyPatch) -> dict[str, tuple[int, str]]:
    """Fake scanner output: command name and mode, to exit code and stdout."""
    outputs: dict[str, tuple[int, str]] = {}
    real = subprocess.run

    def run(args: Sequence[str], **options: Any) -> subprocess.CompletedProcess[str]:
        if args[0] == "git":
            return real(args, **options)
        code, stdout = outputs[f"{args[0]} {args[1]}"]
        return subprocess.CompletedProcess(args, code, stdout, "error: something broke\n")

    monkeypatch.setattr(tools, "locate", lambda tool: Path(tool.name))
    monkeypatch.setattr("subprocess.run", run)
    return outputs


def test_secrets_in_code_cap_security_and_history_only_ones_cost_less(
    make_repo: MakeRepo, tools_output: dict[str, tuple[int, str]]
) -> None:
    repo = make_repo({"app.py": "x\n", "old.py": "x\n"})
    tools_output["gitleaks dir"] = (0, json.dumps([leak("app.py"), leak(".env")]))
    tools_output["gitleaks git"] = (0, "[]")

    assessment = scanners.check_secrets(repo, RUBRIC, GITLEAKS)

    (finding,) = assessment.findings
    assert (finding.file, finding.line, finding.cap) == ("app.py", 3, "secret_in_code")
    assert finding.message == "AWS access token in current code; remove it and rotate it"
    assert "REDACTED" not in finding.message


def test_history_secrets_are_counted_once(
    make_repo: MakeRepo, tools_output: dict[str, tuple[int, str]], tmp_path: Path
) -> None:
    repo = make_repo({"app.py": "x\n"})
    repo = Repo(repo.root, True, repo.files)
    (tmp_path / ".git").mkdir()
    tools_output["gitleaks dir"] = (0, json.dumps([leak(str(tmp_path / "app.py"))]))
    history = [leak("app.py"), leak("gone.py", 9), leak("gone.py", 12)]
    tools_output["gitleaks git"] = (0, json.dumps(history))

    assessment = scanners.check_secrets(repo, RUBRIC, GITLEAKS)

    assert assessment.summary == "Secrets in current code: 1; only in history: 1; likely samples: 0"
    gone = assessment.findings[1]
    assert (gone.file, gone.line, gone.penalty, gone.cap) == ("gone.py", 9, 25, None)


@pytest.mark.parametrize(
    ("cvss", "expected"),
    [("9.8", (40, "critical", "critical_vulnerability")), ("7.5", (20, "high", None)),
     ("5.0", (8, "medium", None)), ("2.1", (3, "low", None)), ("", (8, "medium", None))],
)  # fmt: skip
def test_vulnerabilities_cost_by_severity(
    make_repo: MakeRepo,
    tools_output: dict[str, tuple[int, str]],
    cvss: str,
    expected: tuple[float, str, str | None],
) -> None:
    tools_output["osv-scanner scan"] = (1, osv(package("requests", cvss), package("idna")))

    assessment = scanners.check_vulnerabilities(make_repo({}), RUBRIC, OSV_SCANNER)

    assert assessment is not None
    assert assessment.summary == "Vulnerable packages: 1; known vulnerabilities: 1"
    (finding,) = assessment.findings
    assert (finding.penalty, finding.severity, finding.cap) == expected
    assert finding.file == "uv.lock"
    assert finding.message.startswith("requests 1.0 has a ")


def test_secrets_in_tests_examples_or_docs_are_likely_samples(
    make_repo: MakeRepo, tools_output: dict[str, tuple[int, str]], tmp_path: Path
) -> None:
    repo = make_repo({"tests/certs/server.key": "x\n", "web/app.spec.ts": "x\n"})
    repo = Repo(repo.root, True, repo.files)
    (tmp_path / ".git").mkdir()
    found = [leak("tests/certs/server.key", 1), leak("web/app.spec.ts", entropy=4.0)]
    tools_output["gitleaks dir"] = (0, json.dumps(found))
    tools_output["gitleaks git"] = (0, json.dumps([leak("examples/old.py", entropy=3.0)]))

    assessment = scanners.check_secrets(repo, RUBRIC, GITLEAKS)

    assert assessment.summary == "Secrets in current code: 0; only in history: 0; likely samples: 3"
    assert [(f.file, f.penalty, f.severity, f.cap) for f in assessment.findings] == [
        ("tests/certs/server.key", 3, "low", None),
        ("web/app.spec.ts", 3, "low", None),
        ("examples/old.py", 3, "low", None),
    ]
    assert assessment.findings[0].message == (
        "AWS access token in tests, examples or docs; make sure it's only a sample"
    )


def test_a_package_with_several_vulnerabilities_is_one_finding_at_its_worst(
    make_repo: MakeRepo, tools_output: dict[str, tuple[int, str]]
) -> None:
    tools_output["osv-scanner scan"] = (1, osv(package("filelock", "5.0", "7.5", "2.0", "6.1")))

    assessment = scanners.check_vulnerabilities(make_repo({}), RUBRIC, OSV_SCANNER)

    assert assessment is not None
    assert assessment.summary == "Vulnerable packages: 1; known vulnerabilities: 4"
    (finding,) = assessment.findings
    assert (finding.penalty, finding.severity) == (20, "high")
    assert finding.message == (
        "filelock 1.0 has 4 vulnerabilities, the worst high "
        "(GHSA-0, GHSA-1, GHSA-2 and 1 more); upgrade it"
    )


def test_dependencies_of_examples_and_docs_are_not_the_repositorys(
    make_repo: MakeRepo, tools_output: dict[str, tuple[int, str]]
) -> None:
    examples = osv(package("flask", "9.8"), source="examples/tutorial/requirements.txt")
    tools_output["osv-scanner scan"] = (1, examples)

    assessment = scanners.check_vulnerabilities(make_repo({}), RUBRIC, OSV_SCANNER)

    assert assessment is not None
    assert assessment.findings == ()
    assert assessment.summary == "Vulnerable packages: 0; known vulnerabilities: 0"


def test_no_packages_means_not_assessed(
    make_repo: MakeRepo, tools_output: dict[str, tuple[int, str]]
) -> None:
    tools_output["osv-scanner scan"] = (128, "")

    assert scanners.check_vulnerabilities(make_repo({}), RUBRIC, OSV_SCANNER) is None


def test_missing_and_failing_scanners_say_why_their_criteria_were_not_assessed(
    make_repo: MakeRepo,
    tools_output: dict[str, tuple[int, str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def locate(tool: tools.Tool) -> Path:
        if tool.name == "gitleaks":
            raise tools.ToolMissingError("gitleaks couldn't be downloaded (no connection)")
        return Path(tool.name)

    monkeypatch.setattr(tools, "locate", locate)
    tools_output["osv-scanner scan"] = (127, "")

    missing = scanners.scan_secrets(make_repo({}), RUBRIC)
    failed = scanners.scan_vulnerabilities(make_repo({}), RUBRIC)

    assert missing == NotAssessed(
        "security.secrets",
        "gitleaks couldn't be downloaded (no connection)",
        "Connect to the internet, or install gitleaks",
    )
    assert failed == NotAssessed(
        "security.vulnerable_dependencies", "osv-scanner failed: error: something broke"
    )


def test_scanners_run_the_tools_appraise_downloaded(
    make_repo: MakeRepo, tools_output: dict[str, tuple[int, str]]
) -> None:
    tools_output["gitleaks dir"] = (0, "[]")
    tools_output["osv-scanner scan"] = (128, "")

    secrets = scanners.scan_secrets(make_repo({}), RUBRIC)

    assert isinstance(secrets, Assessment)
    assert secrets.summary == "Secrets in current code: 0; only in history: 0; likely samples: 0"
    assert scanners.scan_vulnerabilities(make_repo({}), RUBRIC) is None


def test_a_scanner_that_cannot_start_is_an_error(
    make_repo: MakeRepo, monkeypatch: pytest.MonkeyPatch
) -> None:
    def run(*_: object, **__: object) -> None:
        raise subprocess.TimeoutExpired("gitleaks", 600)

    repo = make_repo({})
    monkeypatch.setattr("subprocess.run", run)

    with pytest.raises(scanners.ScannerError, match="timed out"):
        scanners.check_secrets(repo, RUBRIC, GITLEAKS)


def test_a_different_secret_of_the_same_kind_in_history_is_kept(
    make_repo: MakeRepo, tools_output: dict[str, tuple[int, str]], tmp_path: Path
) -> None:
    repo = make_repo({"app.py": "x\n"})
    repo = Repo(repo.root, True, repo.files)
    (tmp_path / ".git").mkdir()
    tools_output["gitleaks dir"] = (0, json.dumps([leak("app.py", entropy=4.5)]))
    tools_output["gitleaks git"] = (0, json.dumps([leak("app.py", 8, entropy=3.9)]))

    assessment = scanners.check_secrets(repo, RUBRIC, GITLEAKS)

    assert assessment.summary == "Secrets in current code: 1; only in history: 1; likely samples: 0"


def test_history_is_left_alone_in_a_subfolder(
    make_repo: MakeRepo, tools_output: dict[str, tuple[int, str]]
) -> None:
    repo = make_repo({"app.py": "x\n"})
    repo = Repo(repo.root, True, repo.files)  # tracked by git, but not its top folder
    tools_output["gitleaks dir"] = (0, "[]")

    assessment = scanners.check_secrets(repo, RUBRIC, GITLEAKS)

    assert assessment.summary == "Secrets in current code: 0; only in history: 0; likely samples: 0"


def test_unreadable_scanner_output_is_a_reason(
    make_repo: MakeRepo, tools_output: dict[str, tuple[int, str]]
) -> None:
    tools_output["gitleaks dir"] = (0, "not json")
    tools_output["osv-scanner scan"] = (0, json.dumps({"results": [{"source": {}}]}))

    not_assessed = [
        scanners.scan_secrets(make_repo({}), RUBRIC),
        scanners.scan_vulnerabilities(make_repo({}), RUBRIC),
    ]

    assert not_assessed == [
        NotAssessed("security.secrets", "gitleaks gave output Appraise couldn't read"),
        NotAssessed(
            "security.vulnerable_dependencies", "osv-scanner gave output Appraise couldn't read"
        ),
    ]
