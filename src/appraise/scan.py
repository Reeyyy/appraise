"""Scan a repository: run every check and collect the evidence."""

import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

from appraise import judge
from appraise.history import History, load_history
from appraise.inventory import Repo, load_repo
from appraise.metrics import check_metrics, unmeasured_languages
from appraise.model import Assessment, Evidence, NotAssessed, Summary
from appraise.modernity import check_runtimes
from appraise.practices import check_practices
from appraise.profile import detect
from appraise.rubric import Rubric
from appraise.scanners import check_scanners


def open_repo(root: Path) -> tuple[Repo, History | None]:
    """The repository's own files and, when git has any, its history."""
    repo = load_repo(root)
    return repo, load_history(repo.root) if repo.is_git else None


def scan(root: Path, rubric: Rubric, profile: str | None = None) -> Evidence:
    """Everything Appraise can measure about a repository, plus any valid judgements."""
    repo, history = open_repo(root)
    detected = detect(repo)
    profile = profile or detected.profile
    now = int(time.time())
    summary = Summary(
        name=repo.root.name,
        commit=history.head if history else None,
        profile=profile,
        language=detected.language,
        framework=detected.framework,
        lines=sum(file.lines for file in repo.code),
        age_years=history.age_years(now) if history else None,
        contributors=history.contributors if history else None,
        days_since_last_commit=history.days_since_last_commit(now) if history else None,
    )

    # Scanners and endoflife.date wait on other processes and the network, so they
    # run alongside the metrics, which keep this thread busy.
    with ThreadPoolExecutor() as pool:
        scanning = pool.submit(check_scanners, repo, rubric)
        checking_runtimes = pool.submit(check_runtimes, repo, rubric, date.today())
        measured = (
            *check_practices(repo, rubric),
            *check_metrics(repo, history.changes if history else {}),
        )
        scanned, unscanned = scanning.result()
        runtime = checking_runtimes.result()
    asked = [reference for reference, _, _ in judge.questions(rubric, profile)]
    judged, notes = judge.load_answers(repo, rubric, summary.commit, set(asked))
    assessments: list[Assessment] = [*measured, *scanned, *judged]
    not_assessed: list[NotAssessed] = [*unscanned, *judge.unanswered(asked, judged)]
    if isinstance(runtime, Assessment):
        assessments.append(runtime)
    elif runtime:
        not_assessed.append(runtime)

    unmeasured = unmeasured_languages(repo)
    if unmeasured:
        notes.append(f"Function metrics don't cover {', '.join(unmeasured)}")
    if note := _history_note(repo, history):
        notes.append(note)
    return Evidence(summary, tuple(assessments), tuple(not_assessed), tuple(notes))


def _history_note(repo: Repo, history: History | None) -> str | None:
    """Why history was skipped or is incomplete, if it was."""
    if repo.git_problem:
        return (
            f"git couldn't read this repository ({repo.git_problem}), "
            "so it was scanned as a plain folder, without history"
        )
    if not repo.is_git:
        return "Not a git repository, so history and hotspots were skipped"
    if history is None:
        return "No git history to read yet, so age and hotspots were skipped"
    if history.shallow:
        return "A shallow clone, so age, contributors and hotspots see only recent commits"
    return None
