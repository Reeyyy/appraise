"""The evidence Appraise collects about a repository.

Every check produces findings. A finding costs its criterion some points, so a
criterion scores ``100 - sum(penalties)``, never below 0. Keeping scores a plain
sum of findings is what makes quick wins exact: remove a finding, rescore, and
the difference is the real gain.
"""

from dataclasses import dataclass, field
from typing import Literal

Effort = Literal["small", "medium", "large"]
Severity = Literal["critical", "high", "medium", "low"]
"""How bad a finding is, which the report gives agents and scripts beside what it costs."""
Source = Literal["measured", "judged"]


@dataclass(frozen=True)
class Finding:
    criterion: str
    """The criterion this finding counts against, as ``"dimension.criterion"``."""
    message: str
    penalty: float
    """Points this finding takes off its criterion's 100."""
    severity: Severity
    file: str | None = None
    """Path relative to the repository root, with forward slashes."""
    line: int | None = None
    effort: Effort = "medium"
    """Rough size of the fix."""
    cap: str | None = None
    """Id of the critical cap this finding triggers, if any."""


@dataclass(frozen=True)
class Penalty:
    """What one kind of finding costs, as the rubric sets it."""

    points: int
    severity: Severity
    cap: str | None = None
    """Id of the critical cap this kind of finding triggers, if any."""

    def finding(
        self,
        criterion: str,
        message: str,
        *,
        file: str | None = None,
        line: int | None = None,
        effort: Effort = "medium",
    ) -> Finding:
        """A finding of this kind."""
        return Finding(criterion, message, self.points, self.severity, file, line, effort, self.cap)


@dataclass(frozen=True)
class Assessment:
    """What a check concluded about one criterion."""

    criterion: str
    source: Source
    summary: str
    """One line describing what was checked, e.g. "12 of 340 functions are complex"."""
    findings: tuple[Finding, ...] = ()


@dataclass(frozen=True)
class NotAssessed:
    """Why a check could not assess a criterion, and what would let it."""

    criterion: str
    reason: str
    """Why, as a clause, e.g. "gitleaks is not installed"."""
    fix: str | None = None
    """What to do about it, as a sentence, when anything can be done."""


@dataclass(frozen=True)
class Summary:
    """What the repository is, for the line above the scores."""

    name: str
    commit: str | None
    """HEAD commit, or None outside git."""
    profile: str
    language: str | None
    framework: str | None
    lines: int
    age_years: float | None
    contributors: int | None
    days_since_last_commit: int | None


@dataclass(frozen=True)
class Evidence:
    """Everything collected about one repository, ready to score."""

    summary: Summary
    assessments: tuple[Assessment, ...]
    not_assessed: tuple[NotAssessed, ...] = field(default=())
    """Criteria a check could not assess, with the reason."""
    notes: tuple[str, ...] = field(default=())
    """Limits on the scan as a whole, e.g. git being unreadable."""
