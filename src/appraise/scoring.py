"""Turn evidence into scores.

Pure functions: no I/O, so a score depends only on the rubric, the profile and
the assessments. That is what makes scores repeatable and quick wins exact.
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Literal

from appraise.model import Assessment, Effort, Finding, NotAssessed
from appraise.rubric import Cap, Dimension, Profile, Rubric

Status = Literal["scored", "not_assessed", "not_applicable"]

EFFORT_COST: Mapping[Effort, int] = {"small": 1, "medium": 3, "large": 8}


@dataclass(frozen=True)
class CriterionScore:
    id: str
    """``"dimension.criterion"``."""
    name: str
    weight: int
    status: Status
    score: int | None
    assessment: Assessment | None
    reason: NotAssessed | None = None
    """Why it was not assessed, when a check said."""


@dataclass(frozen=True)
class DimensionScore:
    id: str
    name: str
    weight: int
    score: int | None
    """None when none of its criteria were assessed."""
    band: str | None
    coverage: float
    """Share of the applicable criteria weight that was assessed, from 0 to 1."""
    cap: Cap | None
    """The critical cap that lowered this score, if one did."""
    criteria: tuple[CriterionScore, ...]
    exact: float | None
    """The score before rounding, which quick wins compare."""


@dataclass(frozen=True)
class Scores:
    overall: int
    band: str
    verdict: str
    coverage: float
    """Share of all weight that was assessed, from 0 to 1."""
    dimensions: tuple[DimensionScore, ...]
    exact: float
    """The overall score before rounding."""

    def dimension(self, dimension_id: str) -> DimensionScore:
        return next(d for d in self.dimensions if d.id == dimension_id)


@dataclass(frozen=True)
class QuickWin:
    findings: tuple[Finding, ...]
    """What to fix: one finding, or every finding of a kind when one alone recovers nothing."""
    dimension: str
    before: float | None
    """The dimension's score before rounding, as it is now."""
    after: float | None
    """The dimension's score before rounding, with these findings fixed."""
    gain: float
    """Exact overall points recovered by fixing these findings."""

    @property
    def finding(self) -> Finding:
        """The finding to show for this win."""
        return self.findings[0]

    @property
    def cost(self) -> int:
        return sum(EFFORT_COST[finding.effort] for finding in self.findings)


def score(
    rubric: Rubric,
    profile_id: str,
    assessments: Iterable[Assessment],
    not_assessed: Iterable[NotAssessed] = (),
) -> Scores:
    """Score a repository from its assessments. At least one criterion must be assessed.

    ``not_assessed`` only explains gaps; it never changes a number.
    """
    profile = rubric.profiles[profile_id]
    by_criterion = {assessment.criterion: assessment for assessment in assessments}
    _check_criteria(rubric, by_criterion)
    _check_caps(rubric, by_criterion.values())
    reasons = {reason.criterion: reason for reason in not_assessed}
    dimensions = tuple(
        _score_dimension(rubric, dimension, profile, by_criterion, reasons)
        for dimension in rubric.dimensions
    )
    scored = [(d, d.exact) for d in dimensions if d.exact is not None]
    if not scored:
        message = "no criteria were assessed"
        raise ValueError(message)

    exact = sum(d.weight * value for d, value in scored) / sum(d.weight for d, _ in scored)
    overall = round_score(exact)
    band = rubric.band_for(overall)
    weakest, _ = min(scored, key=lambda pair: pair[1])
    coverage = sum(d.weight * d.coverage for d in dimensions) / sum(d.weight for d in dimensions)
    return Scores(
        overall=overall,
        band=band.name,
        verdict=band.verdict_for(weakest.name),
        coverage=coverage,
        dimensions=dimensions,
        exact=exact,
    )


def quick_wins(
    rubric: Rubric, profile_id: str, assessments: Sequence[Assessment]
) -> list[QuickWin]:
    """The fixes that raise the score, with the exact gain of each, best value for effort first.

    Findings alike in criterion, penalty and cap recover the same score, so each
    kind is rescored once: large repositories can have thousands of findings. When
    fixing one alone recovers nothing, because its criterion is already at 0 or
    another finding holds the same cap, fixing the whole kind is one win.
    """
    baseline = score(rubric, profile_id, assessments)
    kinds: dict[tuple[str, float, str | None], list[Finding]] = {}
    for assessment in assessments:
        for finding in assessment.findings:
            kind = (assessment.criterion, finding.penalty, finding.cap)
            kinds.setdefault(kind, []).append(finding)

    wins = []
    for (criterion, _, _), findings in kinds.items():
        dimension_id = criterion.split(".")[0]
        groups: list[tuple[Finding, ...]] = [(finding,) for finding in findings]
        after = score(rubric, profile_id, without(assessments, groups[0]))
        if after.exact <= baseline.exact:
            groups = [tuple(findings)]
            after = score(rubric, profile_id, without(assessments, findings))
        wins += [
            QuickWin(
                findings=group,
                dimension=dimension_id,
                before=baseline.dimension(dimension_id).exact,
                after=after.dimension(dimension_id).exact,
                gain=after.exact - baseline.exact,
            )
            for group in groups
        ]
    wins.sort(key=lambda win: win.gain / win.cost, reverse=True)
    return [win for win in wins if win.gain > 0]


def without(assessments: Iterable[Assessment], fixed: Iterable[Finding]) -> list[Assessment]:
    """The assessments as they would be with these findings fixed."""
    removed = {id(finding) for finding in fixed}
    return [
        replace(a, findings=tuple(f for f in a.findings if id(f) not in removed))
        for a in assessments
    ]


def _check_criteria(rubric: Rubric, assessed: Iterable[str]) -> None:
    """Refuse an assessment for a criterion the rubric doesn't have, rather than drop it."""
    known = {f"{d.id}.{c.id}" for d in rubric.dimensions for c in d.criteria}
    unknown = sorted(set(assessed) - known)
    if unknown:
        message = f"not in the rubric: {', '.join(unknown)}"
        raise ValueError(message)


def criterion_score(assessment: Assessment) -> float:
    """A criterion's score before rounding: 100 less its findings' penalties, never below 0."""
    return max(0.0, 100 - sum(finding.penalty for finding in assessment.findings))


def _score_dimension(
    rubric: Rubric,
    dimension: Dimension,
    profile: Profile,
    assessments: Mapping[str, Assessment],
    reasons: Mapping[str, NotAssessed],
) -> DimensionScore:
    criteria = []
    scored: list[tuple[int, float, Assessment]] = []  # weight, score and evidence of each
    for criterion in dimension.criteria:
        reference = f"{dimension.id}.{criterion.id}"
        assessment = assessments.get(reference)
        status: Status
        if reference in profile.not_applicable:
            status, value, assessment = "not_applicable", None, None
        elif assessment is None:
            status, value = "not_assessed", None
        else:
            exact = criterion_score(assessment)
            status, value = "scored", round_score(exact)
            scored.append((criterion.weight, exact, assessment))
        reason = reasons.get(reference) if status == "not_assessed" else None
        criteria.append(
            CriterionScore(
                reference, criterion.name, criterion.weight, status, value, assessment, reason
            )
        )

    weight = profile.weights[dimension.id]
    if not scored:
        return DimensionScore(
            id=dimension.id,
            name=dimension.name,
            weight=weight,
            score=None,
            band=None,
            coverage=0.0,
            cap=None,
            criteria=tuple(criteria),
            exact=None,
        )

    applicable = sum(c.weight for c in criteria if c.status != "not_applicable")
    assessed_weight = sum(w for w, _, _ in scored)
    exact = sum(w * value for w, value, _ in scored) / assessed_weight
    cap = _lowest_cap(rubric, [a for _, _, a in scored])
    if cap is not None and cap.maximum < exact:
        exact = cap.maximum
    else:
        cap = None
    value = round_score(exact)
    return DimensionScore(
        id=dimension.id,
        name=dimension.name,
        weight=weight,
        score=value,
        band=rubric.band_for(value).name,
        coverage=assessed_weight / applicable,
        cap=cap,
        criteria=tuple(criteria),
        exact=exact,
    )


def _check_caps(rubric: Rubric, assessments: Iterable[Assessment]) -> None:
    """Fail loudly when a finding names a cap the rubric lacks, or another dimension's."""
    caps = {cap.id: cap.dimension for cap in rubric.caps}
    for finding in (f for a in assessments for f in a.findings if f.cap):
        if caps.get(finding.cap or "") != finding.criterion.split(".")[0]:
            message = f"{finding.criterion} can't set the cap {finding.cap!r}"
            raise ValueError(message)


def _lowest_cap(rubric: Rubric, assessments: Sequence[Assessment]) -> Cap | None:
    """The tightest cap any of these findings sets, if any does."""
    triggered = {f.cap for a in assessments for f in a.findings}
    return min(
        (cap for cap in rubric.caps if cap.id in triggered), key=lambda c: c.maximum, default=None
    )


def round_score(value: float) -> int:
    """Round half up, so 64.5 shows as 65 rather than Python's 64."""
    return int(value + 0.5)
