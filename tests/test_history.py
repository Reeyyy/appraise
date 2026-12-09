import os
import subprocess
from pathlib import Path

from appraise.history import DAY_SECONDS, YEAR_SECONDS, load_history

START = 1_700_000_000


def commit(
    root: Path, path: str, when: int, email: str = "ada@example.com", name: str = "Ada"
) -> None:
    (root / path).parent.mkdir(parents=True, exist_ok=True)
    (root / path).write_text(f"{when}\n", encoding="utf-8")
    subprocess.run(["git", "add", path], cwd=root, check=True)
    date = f"@{when} +0000"
    subprocess.run(
        ["git", "-c", f"user.name={name}", "-c", f"user.email={email}", "commit", "-q", "-m", "x"],
        cwd=root,
        check=True,
        env={**os.environ, "GIT_AUTHOR_DATE": date, "GIT_COMMITTER_DATE": date},
    )


def test_reads_age_people_and_recent_changes(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    commit(tmp_path, "old.py", START)
    commit(tmp_path, "app.py", START + 2 * YEAR_SECONDS, email="Bob@example.com", name="Bob")
    commit(
        tmp_path,
        "app.py",
        START + 2 * YEAR_SECONDS + DAY_SECONDS,
        email="bob@example.com",
        name="Bob",
    )

    history = load_history(tmp_path)

    assert history is not None
    assert len(history.head) == 40
    assert history.contributors == 2
    assert dict(history.changes) == {"app.py": 2}
    now = START + 2 * YEAR_SECONDS + 11 * DAY_SECONDS
    assert history.age_years(now) == 2.0
    assert history.days_since_last_commit(now) == 10


def test_no_history_outside_git_or_before_the_first_commit(tmp_path: Path) -> None:
    assert load_history(tmp_path) is None
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    assert load_history(tmp_path) is None


def test_in_a_subfolder_only_its_own_commits_and_paths_count(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    commit(tmp_path, "web.py", START, email="web@example.com", name="Web")
    commit(tmp_path, "api/café.py", START + DAY_SECONDS)

    history = load_history(tmp_path / "api")

    assert history is not None
    assert dict(history.changes) == {"café.py": 1}
    assert history.contributors == 1
    assert history.first_commit == START + DAY_SECONDS


def test_one_person_with_several_emails_or_names_counts_once(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    commit(tmp_path, "a.py", START, email="ada@work.example", name="Ada Lovelace")
    commit(tmp_path, "b.py", START + 1, email="ada@home.example", name="ada lovelace ")
    commit(tmp_path, "c.py", START + 2, email="ADA@home.example", name="Ada")
    commit(tmp_path, "d.py", START + 3, email="", name="Bob")
    commit(tmp_path, "e.py", START + 4, email="", name="Cy")

    history = load_history(tmp_path)

    assert history is not None
    assert history.contributors == 3


def test_a_mailmap_joins_people_git_would_not(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    commit(tmp_path, "a.py", START, email="ada@example.com", name="Ada")
    commit(tmp_path, "b.py", START + 1, email="al@old.example", name="AL")
    (tmp_path / ".mailmap").write_text(
        "Ada <ada@example.com> AL <al@old.example>\n", encoding="utf-8"
    )

    history = load_history(tmp_path)

    assert history is not None
    assert history.contributors == 1


def test_a_shallow_clone_says_so(tmp_path: Path) -> None:
    source = tmp_path / "source"
    source.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=source, check=True)
    commit(source, "a.py", START)
    commit(source, "b.py", START + DAY_SECONDS)
    clone = tmp_path / "clone"
    subprocess.run(["git", "clone", "-q", "--depth", "1", source.as_uri(), str(clone)], check=True)

    full, shallow = load_history(source), load_history(clone)

    assert full is not None
    assert not full.shallow
    assert shallow is not None
    assert shallow.shallow
