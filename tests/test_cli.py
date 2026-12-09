import io
import json
import runpy
import subprocess
import sys
from collections.abc import Iterator
from importlib.metadata import version
from pathlib import Path

import pytest

from appraise import judge, test_run
from appraise.cli import DISTRIBUTION, main

COMPLEX = "def tangled(x):\n" + "".join(
    f"    if x == {i}:\n        return {i}\n" for i in range(20)
) + "    return 0\n"  # fmt: skip


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A small git repository, scanned without external scanners."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "README.md").write_text("# Shop\n", encoding="utf-8")
    (tmp_path / "shop.py").write_text(COMPLEX, encoding="utf-8")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_shop.py").write_text("x = 1\n" * 12, encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
    subprocess.run(
        ["git", "-c", "user.name=A", "-c", "user.email=a@example.com", "commit", "-qm", "x"],
        cwd=tmp_path,
        check=True,
    )
    return tmp_path


def test_help_describes_the_tool(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exit_info:
        main(["--help"])

    assert exit_info.value.code == 0
    assert "six dimensions" in capsys.readouterr().out


def test_version_matches_package_metadata(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exit_info:
        main(["--version"])

    assert exit_info.value.code == 0
    assert capsys.readouterr().out.strip() == f"appraise {version(DISTRIBUTION)}"


def test_no_arguments_scans_the_current_folder(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main([]) == 0

    lines = capsys.readouterr().out.splitlines()
    assert lines[0].strip("=") == " appraise "
    assert lines[1].startswith(f"{project.name} · Python · ")
    assert any(line.startswith("Maintainability ....") for line in lines)
    assert "quick wins" in lines[lines.index("") + 8]
    assert (
        "Secrets in code or history not assessed: gitleaks couldn't be downloaded "
        "(tests run offline). Connect to the internet, or install gitleaks" in "\n".join(lines)
    )
    assert lines[-1].strip("= ").startswith("overall ")
    assert len(lines[-1]) <= len(lines[0])
    assert all("\x1b[" not in line for line in lines)


def test_json_report(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["scan", str(project), "--json"]) == 0

    report = json.loads(capsys.readouterr().out)
    assert report["repository"]["name"] == project.name
    assert report["repository"]["commit"]


def test_several_repositories_show_as_a_table(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main([".", str(project), "--profile", "library"]) == 0

    opening, header, *rows, closing = capsys.readouterr().out.splitlines()
    assert header.split() == ["repository", "overall", "Security", "Maintain", "Reliable", "Fit",
                              "Modern", "AI", "ready", "assessed"]  # fmt: skip
    assert len(rows) == 2
    assert len(opening) == len(closing) == len(header)
    assert " 2 repositories in " in closing


def test_all_scores_every_repository_in_a_folder(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (project / "notes.txt").write_text("x", encoding="utf-8")
    for name in ("web", "apps/Api", "web/inner", ".cache/hidden", "a/b/c/too-deep"):
        subprocess.run(["git", "init", "-q", name], cwd=project, check=True)

    assert main(["all"]) == 0

    _, _, *rows, closing = capsys.readouterr().out.splitlines()
    assert [row.split()[0] for row in rows] == [project.name, "Api", "web"]
    assert " 3 repositories in " in closing


def test_all_needs_a_repository(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["all", str(tmp_path)]) == 2

    assert "no git repositories in " in capsys.readouterr().err


@pytest.mark.usefixtures("project")
def test_several_reports_as_json(capsys: pytest.CaptureFixture[str]) -> None:
    assert main([".", ".", "--json"]) == 0

    assert len(json.loads(capsys.readouterr().out)) == 2


@pytest.mark.usefixtures("project")
def test_fail_under_fails_on_any_low_dimension(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--fail-under", "0"]) == 0
    assert main(["--fail-under", "100"]) == 1

    assert "appraise: a score of " in capsys.readouterr().err


@pytest.mark.usefixtures("project")
def test_details_lists_findings(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["details", "maintain"]) == 0

    out = capsys.readouterr().out
    assert "tangled() has complexity 21  shop.py:1" in out
    assert "assessed" not in out.splitlines()[-1]  # every criterion is measured


@pytest.mark.usefixtures("project")
def test_details_needs_one_dimension(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["details", "nonsense"]) == 2

    assert "choose one dimension: security, maintainability" in capsys.readouterr().err


@pytest.mark.usefixtures("project")
def test_quick_wins(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["quick-wins", "--limit", "1"]) == 0

    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 5
    assert lines[3].startswith("+")
    assert " 1 fix takes overall " in lines[4]


def test_questions_prepare_the_answers_folder(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["questions"]) == 0

    out = capsys.readouterr().out
    assert "Appraise needs your judgement" in out
    assert "\nsecurity.access_control  (Access control)" in out
    assert "maintainability.dead_code" not in out  # measured, so not asked
    assert "security.injection  (" in out  # unmeasured here: opengrep is offline in tests
    assert (project / ".appraise" / ".gitignore").read_text(encoding="utf-8") == "*\n"
    assert not (project / judge.ANSWERS).exists()


@pytest.mark.parametrize(
    ("link", "target"), [(".appraise", "."), (".appraise/.gitignore", ".gitignore")]
)
def test_questions_never_write_through_a_link(
    project: Path,
    tmp_path_factory: pytest.TempPathFactory,
    capsys: pytest.CaptureFixture[str],
    link: str,
    target: str,
) -> None:
    outside = tmp_path_factory.mktemp("outside")
    (outside / ".gitignore").write_text("precious\n", encoding="utf-8")
    (project / link).parent.mkdir(exist_ok=True)
    (project / link).symlink_to(outside / target, target_is_directory=target == ".")

    assert main(["questions"]) == 2

    assert f"appraise: {link} is a link; remove it and retry" in capsys.readouterr().err
    assert (outside / ".gitignore").read_text(encoding="utf-8") == "precious\n"


def test_questions_refuse_a_file_where_the_answers_folder_goes(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (project / ".appraise").write_text("not a folder\n", encoding="utf-8")

    assert main(["questions"]) == 2

    assert "appraise: .appraise is a file, where the answers folder goes" in capsys.readouterr().err


def test_a_missing_folder_is_a_usage_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as exit_info:
        main([str(tmp_path / "missing")])

    assert exit_info.value.code == 2
    assert "no such folder" in capsys.readouterr().err


def test_runs_as_a_module(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("sys.argv", ["appraise", "--version"])

    with pytest.raises(SystemExit) as exit_info:
        runpy.run_module("appraise", run_name="__main__")

    assert exit_info.value.code == 0
    assert capsys.readouterr().out.startswith("appraise ")


@pytest.mark.usefixtures("project")
def test_writes_to_any_text_stream(monkeypatch: pytest.MonkeyPatch) -> None:
    stream = io.StringIO()
    monkeypatch.setattr("sys.stdout", stream)

    assert main(["questions"]) == 0
    assert stream.getvalue().startswith("Appraise needs your judgement")


def test_install_skill_for_every_agent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(Path, "home", lambda: tmp_path)

    assert main(["install-skill"]) == 0

    for folder in (".claude", ".agents"):
        skill = (tmp_path / folder / "skills" / "appraise" / "SKILL.md").read_text(encoding="utf-8")
        assert skill.startswith("---\nname: appraise\n")
    assert capsys.readouterr().out.count("Installed ") == 2


def test_all_skips_folders_it_cannot_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "locked").mkdir()
    real = Path.iterdir

    def iterdir(path: Path) -> Iterator[Path]:
        if path.name == "locked":
            raise PermissionError(path)
        return real(path)

    monkeypatch.setattr(Path, "iterdir", iterdir)

    assert main(["all", str(tmp_path)]) == 2
    assert "no git repositories in " in capsys.readouterr().err


@pytest.mark.parametrize(
    ("arguments", "error"),
    [
        (["quick-wins", "--limit", "0"], "not a whole number of at least 1: 0"),
        (["quick-wins", "--limit", "-1"], "not a whole number of at least 1: -1"),
    ],
)
def test_bad_arguments_fail_before_scanning(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    arguments: list[str],
    error: str,
) -> None:
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit) as exit_info:
        main(arguments)

    assert exit_info.value.code == 2
    assert error in capsys.readouterr().err


def test_an_ambiguous_dimension_names_the_candidates(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["details", "m", str(project)]) == 2

    assert "choose one dimension: maintainability, modernity" in capsys.readouterr().err


def at_a_terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    """Send output to a person at a terminal, without colour so lines read plainly.

    Call it in the test itself: only there is sys.stdout the stream capsys reads.
    """
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    monkeypatch.setenv("NO_COLOR", "1")


@pytest.mark.parametrize("command", [[], ["details", "security"], ["quick-wins"]])
def test_at_a_terminal_progress_shows_while_scanning_then_the_report(
    project: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    command: list[str],
) -> None:
    at_a_terminal(monkeypatch)

    assert main(command) == 0

    lines = capsys.readouterr().out.splitlines()
    assert [line for line in lines if "= appraise =" in line] == [lines[0]]
    assert lines[1].startswith(f"{project.name} · Python · ")
    rows = [line for line in lines if line.endswith("%]")]
    assert [row.split()[0] for row in rows] == ["Security", "Maintainability", "Reliability",
                                               "Fit", "Modernity", "AI"]  # fmt: skip
    assert rows[-1].endswith("[100%]")
    assert all(len(row) == len(lines[0]) for row in rows)
    assert lines[lines.index(rows[-1]) + 1] == ""
    assert sum(line.startswith(f"{project.name} · ") for line in lines) == 1


def test_at_a_terminal_each_repository_in_a_table_gets_a_progress_line(
    project: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    at_a_terminal(monkeypatch)

    assert main([".", str(project)]) == 0

    opening, first, second, header, *_ = capsys.readouterr().out.splitlines()
    assert first.startswith(f"{project.name} ")
    assert first.endswith("[ 50%]")
    assert second.endswith("[100%]")
    assert header.split()[0] == "repository"
    assert len(opening) == len(first) == len(header)


@pytest.mark.usefixtures("project")
@pytest.mark.parametrize("command", [["--run-tests", "--json"], ["details", "ai", "--run-tests"]])
def test_run_tests_times_the_repositorys_own_suite(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, command: list[str]
) -> None:
    ran: list[object] = []

    def run(*args: object) -> tuple[int, str]:
        ran.append(args)
        return 0, "1 passed"

    monkeypatch.setattr(test_run, "_run", run)

    assert main(command) == 0

    assert len(ran) == 1
    assert "Python tests took " in capsys.readouterr().out


@pytest.mark.usefixtures("project")
def test_tests_only_run_when_asked(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(test_run, "_run", lambda *_: pytest.fail("tests ran unasked"))

    assert main(["--json"]) == 0
