import json
import subprocess
from pathlib import Path

import pytest

from appraise import judge, modernity
from appraise.rubric import load_rubric
from appraise.scan import scan


def test_scans_a_folder_outside_git_with_every_question_answered(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("shutil.which", lambda _: None)
    rubric = load_rubric()
    (tmp_path / "main.tf").write_text('resource "x" "y" {}\n', encoding="utf-8")
    asked = [reference for reference, _, _ in judge.questions(rubric, "infrastructure")]
    answers = [{"criterion": reference, "summary": "Fine", "findings": []} for reference in asked]
    (tmp_path / ".appraise").mkdir()
    (tmp_path / judge.ANSWERS).write_text(
        json.dumps({"commit": None, "answers": answers}), encoding="utf-8"
    )

    evidence = scan(tmp_path, rubric)

    assert evidence.summary.profile == "infrastructure"
    assert evidence.summary.commit is None
    assert evidence.summary.age_years is None
    assert sum(a.source == "judged" for a in evidence.assessments) == len(asked)
    assert "Function metrics don't cover Terraform" in evidence.notes
    assert "Not a git repository, so history and hotspots were skipped" in evidence.notes
    assert {reason.criterion for reason in evidence.not_assessed} == {
        "security.secrets",
        "security.vulnerable_dependencies",
    }


def test_explains_when_git_cannot_read_the_repository(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("shutil.which", lambda _: None)
    (tmp_path / ".git").write_text("broken\n", encoding="utf-8")
    (tmp_path / "app.py").write_text("x = 1\n", encoding="utf-8")

    evidence = scan(tmp_path, load_rubric())

    (note,) = [note for note in evidence.notes if "git couldn't read" in note]
    assert note.endswith("so it was scanned as a plain folder, without history")
    assert not any("Not a git repository" in note for note in evidence.notes)


def test_explains_a_repository_without_commits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("shutil.which", lambda _: None)
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)

    evidence = scan(tmp_path, load_rubric())

    assert "No git history to read yet, so age and hotspots were skipped" in evidence.notes
    waiting = [reason for reason in evidence.not_assessed if reason.reason == judge.WAITING]
    assert len(waiting) == len(judge.QUESTIONS)


def test_explains_a_shallow_clone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("shutil.which", lambda _: None)
    source, clone = tmp_path / "source", tmp_path / "clone"
    source.mkdir()
    (source / "app.py").write_text("x = 1\n", encoding="utf-8")
    for command in (
        ["init", "-q"],
        ["add", "-A"],
        ["-c", "user.name=A", "-c", "user.email=a@b.c", "commit", "-qm", "x"],
    ):
        subprocess.run(["git", *command], cwd=source, check=True)
    subprocess.run(["git", "clone", "-q", "--depth", "1", source.as_uri(), str(clone)], check=True)

    evidence = scan(clone, load_rubric())

    assert (
        "A shallow clone, so age, contributors and hotspots see only recent commits"
        in evidence.notes
    )


@pytest.mark.parametrize("online", [True, False])
def test_runtime_support_is_assessed_or_says_why_not(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, online: bool
) -> None:
    def offline(*_: object, **__: object) -> None:
        raise OSError

    monkeypatch.setattr("shutil.which", lambda _: None)
    monkeypatch.setattr(modernity, "CACHE", tmp_path / "cache")
    monkeypatch.setattr("urllib.request.urlopen", offline)
    if online:
        (tmp_path / "cache").mkdir()
        releases = [{"name": "3.12", "isEol": False, "eolFrom": "2028-10-31"}]
        (tmp_path / "cache" / "python.json").write_text(json.dumps(releases), encoding="utf-8")
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".python-version").write_text("3.12\n", encoding="utf-8")

    evidence = scan(repo, load_rubric())

    criterion = "modernity.runtime_support"
    assessed = [a.summary for a in evidence.assessments if a.criterion == criterion]
    reasons = [r.reason for r in evidence.not_assessed if r.criterion == criterion]
    if online:
        assert (assessed, reasons) == (["Python 3.12 supported until 2028-10-31"], [])
    else:
        assert (assessed, reasons) == ([], ["couldn't reach endoflife.date to check Python 3.12"])
