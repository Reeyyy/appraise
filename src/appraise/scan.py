"""Scan a repository: run every check and collect the evidence."""

import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Protocol

from appraise import habits, judge, practices, structure
from appraise.code_scan import CRITERIA as CODE_CRITERIA
from appraise.code_scan import check_code
from appraise.conventions import CRITERION as CONVENTIONS
from appraise.conventions import check_conventions
from appraise.freshness import CRITERION as FRESHNESS
from appraise.freshness import check_freshness
from appraise.history import History, load_history
from appraise.inventory import Repo, load_repo
from appraise.metrics import check_metrics, unmeasured_languages
from appraise.model import Assessment, Evidence, NotAssessed, Summary
from appraise.modernity import check_runtimes
from appraise.profile import detect
from appraise.rubric import Rubric
from appraise.scanners import scan_secrets, scan_vulnerabilities
from appraise.test_run import CRITERION as TEST_SPEED
from appraise.test_run import check_test_speed
from appraise.type_coverage import CRITERION as TYPES
from appraise.type_coverage import check_type_coverage

type Outcome = Assessment | NotAssessed | None


@dataclass(frozen=True)
class Context:
    """What every check may look at."""

    repo: Repo
    rubric: Rubric
    profile: str
    changes: Mapping[str, int]
    """Commits touching each file recently, for hotspots; empty without history."""
    today: date
    run_tests: bool = False
    """Whether the repository's own tests may be run."""


@dataclass(frozen=True)
class Check:
    """One check, and every criterion it can assess."""

    criteria: tuple[str, ...]
    run: Callable[[Context], Iterable[Outcome]]


CHECKS: tuple[Check, ...] = (
    Check(("security.secrets",), lambda c: [scan_secrets(c.repo, c.rubric)]),
    Check(
        ("security.vulnerable_dependencies",), lambda c: [scan_vulnerabilities(c.repo, c.rubric)]
    ),
    Check(CODE_CRITERIA, lambda c: check_code(c.repo, c.rubric)),
    Check(("security.supply_chain",), lambda c: [practices.supply_chain(c.repo, c.rubric)]),
    Check(
        (
            "maintainability.complexity",
            "maintainability.size",
            "maintainability.duplication",
            "maintainability.hotspots",
        ),
        lambda c: check_metrics(c.repo, c.changes),
    ),
    Check(("reliability.test_ratio",), lambda c: [practices.test_ratio(c.repo, c.rubric)]),
    Check(
        ("reliability.automated_testing",),
        lambda c: [practices.automated_testing(c.repo, c.rubric)],
    ),
    Check(("modernity.runtime_support",), lambda c: [check_runtimes(c.repo, c.rubric, c.today)]),
    Check(("ai_readiness.documentation",), lambda c: [practices.documentation(c.repo, c.rubric)]),
    Check(("ai_readiness.context_size",), lambda c: [practices.context_size(c.repo, c.rubric)]),
    Check((FRESHNESS,), lambda c: [check_freshness(c.repo)]),
    Check((structure.COUPLING,), lambda c: [structure.check_coupling(c.repo, c.rubric)]),
    Check(
        (structure.DEAD_CODE,),
        lambda c: [structure.check_dead_code(c.repo, c.rubric, c.profile)],
    ),
    Check((habits.ERRORS,), lambda c: [habits.check_error_handling(c.repo, c.rubric)]),
    Check((habits.TESTS,), lambda c: [habits.check_test_quality(c.repo)]),
    Check((TYPES,), lambda c: [check_type_coverage(c.repo)]),
    Check((CONVENTIONS,), lambda c: [check_conventions(c.repo, c.rubric)]),
    Check((TEST_SPEED,), lambda c: [check_test_speed(c.repo)] if c.run_tests else []),
)
"""Every measuring check, in no particular order: they run side by side."""


class Progress(Protocol):
    """Told what a scan will assess, then about each criterion as it's settled."""

    def start(self, summary: Summary, criteria: Sequence[str]) -> None: ...

    def done(self, criterion: str, assessed: bool) -> None: ...


def open_repo(root: Path) -> tuple[Repo, History | None]:
    """The repository's own files and, when git has any, its history."""
    repo = load_repo(root)
    return repo, load_history(repo.root) if repo.is_git else None


def scan(
    root: Path,
    rubric: Rubric,
    profile: str | None = None,
    progress: Progress | None = None,
    *,
    run_tests: bool = False,
) -> Evidence:
    """Everything Appraise can measure about a repository, plus any valid judgements.

    ``run_tests`` runs the repository's own test suites to time them.
    """
    progress = progress or _Quiet()
    repo, history = open_repo(root)
    detected = detect(repo)
    profile = profile or detected.profile
    summary = _summary(repo, history, profile, detected.language, detected.framework)
    applicable = _applicable(rubric, profile)
    progress.start(summary, applicable)

    changes = history.changes if history else {}
    context = Context(repo, rubric, profile, changes, date.today(), run_tests)
    measured, failed = _measure(context, set(applicable), progress)
    asked = [r for r, _, _ in judge.questions(rubric, profile) if r not in measured]
    judged, notes = judge.load_answers(repo, rubric, summary.commit, set(asked))
    answered = {assessment.criterion for assessment in judged}
    for criterion in asked:
        progress.done(criterion, criterion in answered)

    # A tool's reason comes last, so it's the one shown: it says what to do.
    waiting = [r for r in judge.unanswered(asked, judged) if r.criterion not in failed]
    return Evidence(
        summary,
        (*measured.values(), *judged),
        (*waiting, *failed.values()),
        (*notes, *_scan_notes(repo, history)),
    )


class _Quiet:
    """Progress nobody watches."""

    def start(self, summary: Summary, criteria: Sequence[str]) -> None:
        pass

    def done(self, criterion: str, assessed: bool) -> None:
        pass


def _applicable(rubric: Rubric, profile: str) -> list[str]:
    """Every criterion that applies to the profile, in rubric order."""
    skipped = rubric.profiles[profile].not_applicable
    return [
        reference
        for dimension in rubric.dimensions
        for criterion in dimension.criteria
        if (reference := f"{dimension.id}.{criterion.id}") not in skipped
    ]


def _measure(
    context: Context, applicable: set[str], progress: Progress
) -> tuple[dict[str, Assessment], dict[str, NotAssessed]]:
    """Run every check side by side, reporting each criterion as its check finishes.

    Judged criteria a check settles are reported by the judging step instead, so
    a criterion is reported once, when it's final.
    """
    measured: dict[str, Assessment] = {}
    failed: dict[str, NotAssessed] = {}
    judged = set(judge.QUESTIONS)
    with ThreadPoolExecutor() as pool:
        running = {pool.submit(_run, check, context): check for check in CHECKS}
        for future in as_completed(running):
            for outcome in future.result():
                if isinstance(outcome, Assessment):
                    measured[outcome.criterion] = outcome
                elif isinstance(outcome, NotAssessed):
                    failed[outcome.criterion] = outcome
            for criterion in running[future].criteria:
                final = criterion in measured or criterion not in judged
                if criterion in applicable and final:
                    progress.done(criterion, criterion in measured)
    return measured, failed


def _run(check: Check, context: Context) -> list[Outcome]:
    return list(check.run(context))


def _summary(
    repo: Repo, history: History | None, profile: str, language: str | None, framework: str | None
) -> Summary:
    now = int(time.time())
    return Summary(
        name=repo.root.name,
        commit=history.head if history else None,
        profile=profile,
        language=language,
        framework=framework,
        lines=sum(file.lines for file in repo.code),
        age_years=history.age_years(now) if history else None,
        contributors=history.contributors if history else None,
        days_since_last_commit=history.days_since_last_commit(now) if history else None,
    )


def _scan_notes(repo: Repo, history: History | None) -> list[str]:
    """Limits on the scan as a whole: languages without metrics, and missing history."""
    notes = []
    if unmeasured := unmeasured_languages(repo):
        notes.append(f"Function metrics don't cover {', '.join(unmeasured)}")
    if note := _history_note(repo, history):
        notes.append(note)
    return notes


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
