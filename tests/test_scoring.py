import pytest

from appraise.model import Assessment, Finding, NotAssessed
from appraise.rubric import PENALTIES, Rubric, parse_rubric
from appraise.scoring import criterion_score, quick_wins, score, without


def small_rubric() -> Rubric:
    """Two dimensions, easy to score by hand."""
    return parse_rubric(
        {
            "version": 1,
            "bands": [
                {"name": "green", "min": 80, "verdict": "Healthy"},
                {"name": "amber", "min": 40, "verdict": "Fix {weakest}"},
                {"name": "red", "min": 0, "verdict": "Major work needed"},
            ],
            "dimensions": [
                {
                    "id": "safety",
                    "name": "Safety",
                    "short": "Safety",
                    "question": "Is it safe?",
                    "criteria": [
                        {"id": "locks", "name": "Locks", "weight": 75},
                        {"id": "alarms", "name": "Alarms", "weight": 25},
                    ],
                },
                {
                    "id": "comfort",
                    "name": "Comfort",
                    "short": "Comfort",
                    "question": "Is it comfortable?",
                    "criteria": [
                        {"id": "chairs", "name": "Chairs", "weight": 50},
                        {"id": "lights", "name": "Lights", "weight": 50},
                    ],
                },
            ],
            "profiles": [
                {
                    "id": "general",
                    "name": "General",
                    "weights": {"safety": 60, "comfort": 40},
                    "not_applicable": [],
                },
                {
                    "id": "outdoor",
                    "name": "Outdoor",
                    "weights": {"safety": 50, "comfort": 50},
                    "not_applicable": ["comfort.lights"],
                },
            ],
            "caps": [
                {"id": "door_open", "description": "Door open", "dimension": "safety", "max": 30}
            ],
            "severities": {"critical": 40, "high": 20, "medium": 8, "low": 3},
            "penalties": {penalty: {"points": 10, "severity": "low"} for penalty in PENALTIES},
        }
    )


def assess(criterion: str, *penalties: float, cap: str | None = None) -> Assessment:
    findings = tuple(
        Finding(criterion, f"issue {i}", penalty, "low", cap=cap)
        for i, penalty in enumerate(penalties)
    )
    return Assessment(criterion, "measured", "checked", findings)


def test_criterion_score_is_100_less_penalties_and_never_negative() -> None:
    assert criterion_score(assess("safety.locks")) == 100
    assert criterion_score(assess("safety.locks", 12.5, 20)) == 67.5
    assert criterion_score(assess("safety.locks", 80, 80)) == 0


def test_dimensions_and_overall_are_weighted_means() -> None:
    scores = score(
        small_rubric(),
        "general",
        [
            assess("safety.locks", 40),  # 60
            assess("safety.alarms"),  # 100
            assess("comfort.chairs", 20),  # 80
            assess("comfort.lights", 50),  # 50
        ],
    )

    assert scores.dimension("safety").score == 70  # 60 * 0.75 + 100 * 0.25
    assert scores.dimension("comfort").score == 65  # (80 + 50) / 2
    assert scores.overall == 68  # 70 * 0.6 + 65 * 0.4 = 68
    assert scores.band == "amber"
    assert scores.verdict == "Fix Comfort"
    assert scores.coverage == 1.0


def test_unassessed_criteria_share_their_weight_and_lower_coverage() -> None:
    scores = score(small_rubric(), "general", [assess("safety.alarms", 10)])

    safety = scores.dimension("safety")
    assert safety.score == 90
    assert safety.coverage == 0.25
    assert scores.dimension("comfort").score is None
    assert scores.overall == 90
    assert scores.coverage == pytest.approx(0.25 * 0.6)
    assert [c.status for c in safety.criteria] == ["not_assessed", "scored"]


def test_not_applicable_criteria_are_skipped_without_lowering_coverage() -> None:
    scores = score(
        small_rubric(),
        "outdoor",
        [assess("comfort.chairs", 30), assess("comfort.lights", 100)],
    )

    comfort = scores.dimension("comfort")
    assert comfort.score == 70
    assert comfort.coverage == 1.0
    assert comfort.criteria[1].status == "not_applicable"
    assert comfort.criteria[1].assessment is None


def test_critical_cap_limits_the_dimension() -> None:
    scores = score(small_rubric(), "general", [assess("safety.locks", 5, cap="door_open")])

    safety = scores.dimension("safety")
    assert safety.score == 30
    assert safety.cap is not None
    assert safety.cap.id == "door_open"


def test_cap_above_the_score_is_not_reported() -> None:
    scores = score(small_rubric(), "general", [assess("safety.locks", 90, cap="door_open")])

    assert scores.dimension("safety").score == 10
    assert scores.dimension("safety").cap is None


def test_reasons_explain_only_criteria_that_were_not_assessed() -> None:
    reasons = [
        NotAssessed("safety.locks", "no key"),
        NotAssessed("safety.alarms", "no power", "Plug it in"),
        NotAssessed("comfort.lights", "dark"),
    ]
    assessments = [assess("safety.locks", 10), assess("comfort.chairs")]

    scores = score(small_rubric(), "outdoor", assessments, reasons)

    locks, alarms = scores.dimension("safety").criteria
    assert locks.reason is None  # assessed after all
    assert alarms.reason == reasons[1]
    assert scores.dimension("comfort").criteria[1].reason is None  # not applicable
    assert scores == score(small_rubric(), "outdoor", assessments, reasons)
    assert scores.overall == score(small_rubric(), "outdoor", assessments).overall


def test_rounds_half_up() -> None:
    scores = score(small_rubric(), "general", [assess("safety.locks", 35.5)])

    assert scores.dimension("safety").score == 65  # 64.5 rounds up


def test_scoring_needs_at_least_one_assessed_criterion() -> None:
    with pytest.raises(ValueError, match="no criteria were assessed"):
        score(small_rubric(), "general", [])


def test_quick_wins_report_exact_gains_best_value_first() -> None:
    small = Finding("comfort.chairs", "wobbly chair", 10, "low", effort="small")
    large = Finding(
        "safety.locks", "replace every lock", 10, "low", effort="large"
    )  # gain 4.5, cost 8
    free = Finding("comfort.lights", "already priced in", 0, "low", effort="small")
    assessments = [
        Assessment("safety.locks", "measured", "checked", (large,)),
        Assessment("comfort.chairs", "measured", "checked", (small,)),
        Assessment("comfort.lights", "measured", "checked", (free,)),
    ]

    wins = quick_wins(small_rubric(), "general", assessments)

    assert [win.finding for win in wins] == [small, large]  # zero-gain finding dropped
    chair = wins[0]
    assert (chair.before, chair.after) == (95, 100)
    assert chair.gain == pytest.approx(2.0)  # 5 comfort points x 0.4
    fixed = score(small_rubric(), "general", [assessments[0], assessments[2]])
    assert chair.gain == pytest.approx(
        fixed.exact - score(small_rubric(), "general", assessments).exact
    )


def test_a_floored_criterion_is_one_win_for_all_its_findings() -> None:
    findings = tuple(Finding("comfort.chairs", f"chair {n}", 40, "low") for n in range(4))
    assessments = [Assessment("comfort.chairs", "measured", "checked", findings)]

    (win,) = quick_wins(small_rubric(), "general", assessments)

    assert win.findings == findings
    assert (win.before, win.after, win.cost) == (0, 100, 12)


def test_one_cap_held_by_two_findings_is_one_win_for_both() -> None:
    doors = tuple(Finding("safety.locks", f"door {n}", 1, "low", cap="door_open") for n in range(2))
    assessments = [Assessment("safety.locks", "measured", "checked", doors)]

    (win,) = quick_wins(small_rubric(), "general", assessments)

    assert win.findings == doors
    assert (win.before, win.after) == (30, 100)


def test_gains_are_exact_even_below_a_rounded_point() -> None:
    tiny = Finding("comfort.chairs", "slightly wobbly", 0.25, "low")
    assessments = [Assessment("comfort.chairs", "measured", "checked", (tiny,))]

    (win,) = quick_wins(small_rubric(), "general", assessments)

    assert win.gain == pytest.approx(0.25)
    assert win.before == pytest.approx(99.75)
    assert win.after == 100


def test_without_removes_exactly_the_given_findings() -> None:
    first = Finding("safety.locks", "same text", 10, "low")
    twin = Finding("safety.locks", "same text", 10, "low")
    assessments = [Assessment("safety.locks", "measured", "checked", (first, twin))]

    (fixed,) = without(assessments, [first])

    assert len(fixed.findings) == 1
    assert fixed.findings[0] is twin


@pytest.mark.parametrize("cap", ["door_opne", "door_open"])
def test_a_cap_must_exist_and_belong_to_the_findings_dimension(cap: str) -> None:
    criterion = "comfort.chairs" if cap == "door_open" else "safety.locks"
    finding = Finding(criterion, "typo or wrong dimension", 10, "low", cap=cap)

    with pytest.raises(ValueError, match=f"can't set the cap '{cap}'"):
        score(small_rubric(), "general", [Assessment(criterion, "measured", "x", (finding,))])


def test_a_criterion_missing_from_the_rubric_is_refused() -> None:
    typo = Assessment("comfort.chiars", "measured", "checked")

    with pytest.raises(ValueError, match=r"not in the rubric: comfort\.chiars"):
        score(small_rubric(), "general", [typo])
