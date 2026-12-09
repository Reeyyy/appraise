"""The JSON report: the one contract every output and integration reads.

Its shape is defined by ``report.schema.json`` and versioned by ``SCHEMA_VERSION``.
Any change to the shape must update both.
"""

from dataclasses import asdict
from importlib.metadata import version
from typing import Any

from appraise.model import Evidence, Finding, NotAssessed
from appraise.rubric import Dimension, Rubric
from appraise.scoring import (
    CriterionScore,
    DimensionScore,
    QuickWin,
    Scores,
    quick_wins,
    score,
    without,
)
from appraise.terminal import describe

SCHEMA_VERSION = 2
QUICK_WINS = 3
"""How many of the best quick wins the report carries, unless asked for more."""


def build_report(
    evidence: Evidence, scores: Scores, rubric: Rubric, wins: int = QUICK_WINS
) -> dict[str, Any]:
    """Describe a scored repository as JSON-ready data, with its best ``wins`` quick wins."""
    defined = {dimension.id: dimension for dimension in rubric.dimensions}
    return {
        "schema_version": SCHEMA_VERSION,
        "appraise_version": version("repoappraise"),
        "rubric_version": rubric.version,
        "repository": asdict(evidence.summary)
        | {"description": describe(evidence.summary, rubric)},
        "overall": {
            "score": scores.overall,
            "band": scores.band,
            "verdict": scores.verdict,
            "weakest": _weakest(scores),
            "coverage": round(scores.coverage, 3),
        },
        "dimensions": [_dimension(d, defined[d.id], rubric) for d in scores.dimensions],
        "quick_wins": _quick_wins(evidence, scores, rubric, wins),
        "notes": list(evidence.notes),
    }


def _quick_wins(evidence: Evidence, scores: Scores, rubric: Rubric, limit: int) -> dict[str, Any]:
    """The best quick wins, and the overall score once all of them are fixed."""
    profile = evidence.summary.profile
    best = quick_wins(rubric, profile, evidence.assessments)[:limit]
    fixed = [finding for win in best for finding in win.findings]
    after = score(rubric, profile, without(evidence.assessments, fixed))
    gain = round(after.exact - scores.exact, 3)
    return {"overall": after.overall, "gain": gain, "fixes": [_win(win) for win in best]}


def _win(win: QuickWin) -> dict[str, Any]:
    return {
        "criterion": win.finding.criterion,
        "dimension": win.dimension,
        **_finding(win.finding),
        "findings": len(win.findings),
        "before": _exact(win.before),
        "after": _exact(win.after),
        "gain": round(win.gain, 3),
    }


def _exact(value: float | None) -> float | None:
    """A score before rounding, as precise as coverage."""
    return None if value is None else round(value, 3)


def _weakest(scores: Scores) -> str:
    """The assessed dimension with the lowest exact score, the one the verdict names."""
    assessed = [d for d in scores.dimensions if d.exact is not None]
    return min(assessed, key=lambda d: d.exact or 0).id


def _dimension(dimension: DimensionScore, rule: Dimension, rubric: Rubric) -> dict[str, Any]:
    cap = dimension.cap
    cap_data = (
        None if cap is None else {"id": cap.id, "description": cap.description, "max": cap.maximum}
    )
    return {
        "id": dimension.id,
        "name": dimension.name,
        "short": rule.short,
        "question": rule.question,
        "weight": dimension.weight,
        "score": dimension.score,
        "band": dimension.band,
        "coverage": round(dimension.coverage, 3),
        "cap": cap_data,
        "criteria": [_criterion(criterion, rubric) for criterion in dimension.criteria],
    }


def _criterion(criterion: CriterionScore, rubric: Rubric) -> dict[str, Any]:
    assessment = criterion.assessment
    return {
        "id": criterion.id,
        "name": criterion.name,
        "weight": criterion.weight,
        "status": criterion.status,
        "score": criterion.score,
        "band": None if criterion.score is None else rubric.band_for(criterion.score).name,
        "source": assessment.source if assessment else None,
        "summary": assessment.summary if assessment else None,
        "findings": [_finding(finding) for finding in assessment.findings] if assessment else [],
        "reason": _reason(criterion.reason),
    }


def _reason(reason: NotAssessed | None) -> dict[str, Any] | None:
    return None if reason is None else {"text": reason.reason, "fix": reason.fix}


def _finding(finding: Finding) -> dict[str, Any]:
    fields = {key: value for key, value in asdict(finding).items() if key != "criterion"}
    return fields | {"penalty": round(finding.penalty, 3)}  # as precise as coverage
