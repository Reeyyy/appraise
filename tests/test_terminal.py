import re
from dataclasses import replace
from typing import Any

import pytest
from conftest import report_for

from appraise import terminal
from appraise.model import Assessment, Evidence, Finding
from appraise.rubric import load_rubric
from appraise.terminal import Style

RUBRIC = load_rubric()
PLAIN = Style(enabled=False)


def verdict(report: dict[str, Any]) -> str:
    overall = report["overall"]
    return (
        f"overall {overall['score']} {overall['band'].upper()} · {overall['verdict']} · "
        f"{overall['coverage']:.0%} assessed"
    )


def test_overview_reads_like_a_pytest_run(report: dict[str, Any]) -> None:
    lines = terminal.overview(report, 1.5, PLAIN).splitlines()

    assert lines[:4] == [
        f"{'=' * 35} appraise {'=' * 35}",
        "shop · Python · FastAPI web service · 42k lines · 3 yrs old · 4 contributors · "
        "active this week",
        "",
        f"Security {'.' * 25}  30 RED     capped: secret committed in current code · 40% assessed",
    ]
    assert f"{'-' * 34} quick wins {'-' * 34}" in lines
    assert lines[lines.index("More: appraise quick-wins · appraise details security") - 3][0] == "+"
    assert lines[-4:-1] == [
        "2 criteria not assessed: waiting for an agent's judgement. Run appraise questions",
        "Duplication not assessed: the duplication check failed",
        "gitleaks scanned the current files only",
    ]
    assert lines[-1].strip("= ") == f"{verdict(report)} in 1.50s"
    assert len(lines[-1]) == PLAIN.width


def test_overview_without_quick_wins_or_notes(evidence: Evidence) -> None:
    report = report_for(replace(evidence, not_assessed=(), notes=()), wins=0)

    text = terminal.overview(report, 1.5, PLAIN)

    assert "quick wins" not in text
    assert " notes " not in text


def test_quick_wins_show_whenever_they_gain_anything(report: dict[str, Any]) -> None:
    report["quick_wins"]["overall"] = report["overall"]["score"]

    assert "quick wins" in terminal.overview(report, 1.5, PLAIN)


def test_colour_follows_the_band(report: dict[str, Any]) -> None:
    lines = terminal.overview(report, 1.5, Style(enabled=True)).splitlines()

    assert "\x1b[31m\x1b[1m 30\x1b[0m\x1b[0m \x1b[31mRED   \x1b[0m" in lines[3]
    assert lines[-2] == "\x1b[2mgitleaks scanned the current files only\x1b[0m"
    band = report["overall"]["band"]
    assert lines[-1].startswith(f"\x1b[{terminal.COLOURS[band]}m\x1b[1m===")


def test_rules_fill_the_width_and_fit_long_titles() -> None:
    assert Style(enabled=False, width=11).rule("odd") == "=== odd ==="
    assert Style(enabled=False, width=12).rule("odd", "-") == "--- odd ----"
    assert Style(enabled=False, width=9).rule("tight") == "= tight ="
    assert Style(enabled=False, width=10).rule("much too long") == "much too long"


def test_details_show_each_criterion_and_finding(report: dict[str, Any]) -> None:
    lines = terminal.details(report, "maintainability", 1.5, PLAIN).splitlines()

    assert lines[3:5] == ["Can it keep being worked on?", ""]
    assert f"Complexity {'.' * 23}  83   20%  2 of 120 functions are complex" in lines
    assert "    -8    checkout() has complexity 24  shop/cart.py:40" in lines
    assert f"Duplication {'.' * 22}  --   15%  not assessed: the duplication check failed" in lines
    assert f"Dead code {'.' * 24}  --   10%  not assessed" in lines
    assert lines[-1].strip("= ") == "Maintainability 83 GREEN · 20% assessed in 1.50s"


def test_details_colour_each_criterion_by_its_band(report: dict[str, Any]) -> None:
    lines = terminal.details(report, "maintainability", 1.5, Style(enabled=True)).splitlines()

    assert any(line.startswith("Complexity ") and "\x1b[32m\x1b[1m 83" in line for line in lines)


def test_details_say_why_a_criterion_was_not_assessed_and_how_to_fix_it(
    report: dict[str, Any],
) -> None:
    lines = terminal.details(report, "security", 1.5, PLAIN).splitlines()

    unsafe = lines.index(
        f"Unsafe code {'.' * 22}  --   15%  not assessed: waiting for an agent's judgement"
    )
    assert lines[unsafe + 1] == "    Run appraise questions"
    assert lines[unsafe + 2].startswith("Access control ...")  # the same fix shows once


def test_details_of_a_dimension_nothing_assessed(evidence: Evidence) -> None:
    report = report_for(replace(evidence, assessments=evidence.assessments[:1]))

    last = terminal.details(report, "modernity", 1.5, PLAIN).splitlines()[-1]

    assert last.strip("= ") == "Modernity -- not assessed in 1.50s"


def test_a_fully_assessed_capped_dimension_shows_only_the_cap(evidence: Evidence) -> None:
    security = next(d for d in RUBRIC.dimensions if d.id == "security")
    leak = Finding("security.secrets", "Key", 50, "critical", cap="secret_in_code")
    assessments = tuple(
        Assessment(f"security.{c.id}", "measured", "checked", (leak,) if c.id == "secrets" else ())
        for c in security.criteria
    )
    report = report_for(replace(evidence, assessments=assessments, not_assessed=()))

    last = terminal.details(report, "security", 0.2, PLAIN).splitlines()[-1]

    assert " Security 30 RED · capped: secret committed in current code in 0.20s " in last


def test_quick_wins_list(evidence: Evidence) -> None:
    report = report_for(evidence, wins=10)
    wins = report["quick_wins"]

    lines = terminal.quick_wins(report, 1.5, PLAIN).splitlines()

    assert lines[3].startswith("+")
    assert "Security 30 → 100" in lines[3]
    assert lines[3].endswith("config/settings.py:12")
    assert any("No CSV export, claimed in README" in line for line in lines)
    overall = report["overall"]["score"]
    total = f" {len(wins['fixes'])} fixes take overall {overall} → {wins['overall']} in 1.50s "
    assert total in lines[-1]


def test_a_gain_under_a_point_still_shows(report: dict[str, Any]) -> None:
    wins = report["quick_wins"]
    wins["fixes"], wins["overall"], wins["gain"] = (
        wins["fixes"][:1],
        report["overall"]["score"],
        0.4,
    )

    lines = terminal.quick_wins(report, 1.5, PLAIN).splitlines()

    assert f" 1 fix adds 0.4 to overall {report['overall']['score']} in 1.50s " in lines[-1]


def test_no_quick_wins(report: dict[str, Any]) -> None:
    report["quick_wins"]["fixes"] = []

    lines = terminal.quick_wins(report, 1.5, PLAIN).splitlines()

    assert lines[-2:] == [
        "Nothing found would raise the score.",
        f"{'=' * 28} no quick wins in 1.50s {'=' * 28}",
    ]


def test_table_puts_repositories_side_by_side(report: dict[str, Any]) -> None:
    other = report | {"repository": report["repository"] | {"name": "a-longer-name"}}
    other = other | {"overall": report["overall"] | {"score": 12, "band": "red"}}

    lines = terminal.table([report, other], 2.5, Style(enabled=True)).splitlines()

    assert "repository     overall  Security  Maintain" in lines[1]
    assert lines[2].startswith("shop           ")
    assert lines[3].startswith("a-longer-name  ")
    assert lines[-1].startswith(f"\x1b[{terminal.COLOURS['red']}m")  # the lowest band
    assert " 2 repositories in 2.50s " in lines[-1]


def test_control_characters_from_the_repository_never_reach_the_terminal(
    evidence: Evidence,
) -> None:
    hostile = Finding(
        "maintainability.complexity", "x\x1b]0;owned\x07 y", 8, "low", "a\x1b[2Jb.py", 1
    )
    assessments = tuple(
        replace(a, findings=(hostile,)) if a.criterion == hostile.criterion else a
        for a in evidence.assessments
    )
    report = report_for(replace(evidence, assessments=assessments))

    text = terminal.details(report, "maintainability", 1.5, Style(enabled=True))

    assert "\x1b]" not in text
    assert "\x1b[2J" not in text
    assert "x?]0;owned? y  \x1b[2ma?[2Jb.py:1\x1b[0m" in text


def test_details_end_with_the_notes(report: dict[str, Any]) -> None:
    lines = terminal.details(report, "security", 1.5, PLAIN).splitlines()

    assert lines[-2] == "gitleaks scanned the current files only"


def test_a_quick_win_for_many_findings_says_how_many(evidence: Evidence) -> None:
    criterion = "maintainability.complexity"
    findings = tuple(Finding(criterion, f"f{n}() is complex", 40, "low") for n in range(4))
    assessments = tuple(
        replace(a, findings=findings) if a.criterion == criterion else a
        for a in evidence.assessments
    )
    report = report_for(replace(evidence, assessments=assessments), wins=10)

    (fix,) = (fix for fix in report["quick_wins"]["fixes"] if fix["criterion"] == criterion)
    lines = terminal.quick_wins(report, 1.5, PLAIN).splitlines()

    assert fix["findings"] == 4
    assert any("f0() is complex, and 3 more like it" in line for line in lines)


@pytest.mark.parametrize(
    ("before", "after", "shown"),
    [(30.0, 100.0, "30 → 100"), (98.2, 98.4, "98.2 → 98.4"), (None, None, "-- → --")],
)
def test_a_change_shows_a_decimal_only_when_rounding_hides_it(
    before: float | None, after: float | None, shown: str
) -> None:
    assert terminal._change(before, after) == shown


def test_description_names_language_framework_and_kind(evidence: Evidence) -> None:
    assert terminal.describe(evidence.summary, RUBRIC) == (
        "Python · FastAPI web service · 42k lines · 3 yrs old · 4 contributors · active this week"
    )


@pytest.mark.parametrize(
    ("facts", "expected"),
    [
        ((9_999, 0.4, 1, 20), "9,999 lines · 5 months old · 1 contributor · active this month"),
        ((12_000, 1.2, 2, 400), "12k lines · 1 yr old · 2 contributors · last commit 1 yr ago"),
        (
            (1, 0.01, 3, 90),
            "1 line · under a month old · 3 contributors · last commit 3 months ago",
        ),
    ],
)
def test_description_wording(
    evidence: Evidence, facts: tuple[int, float, int, int], expected: str
) -> None:
    lines, age, contributors, days = facts
    summary = replace(
        evidence.summary,
        profile="general",
        framework=None,
        lines=lines,
        age_years=age,
        contributors=contributors,
        days_since_last_commit=days,
    )

    assert terminal.describe(summary, RUBRIC) == f"Python · {expected}"


def test_description_outside_git(evidence: Evidence) -> None:
    summary = replace(
        evidence.summary,
        profile="library",
        framework=None,
        age_years=None,
        contributors=None,
        days_since_last_commit=None,
    )

    assert terminal.describe(summary, RUBRIC) == "Python · library · 42k lines"


def criterion(**changes: object) -> dict[str, Any]:
    return {"summary": None, "status": "not_assessed", "reason": None} | changes


@pytest.mark.parametrize(
    ("changes", "label"),
    [
        ({"summary": "3 of 9 checked"}, "3 of 9 checked"),
        ({}, "not assessed"),
        ({"status": "not_applicable"}, "not applicable"),
        ({"reason": {"text": "no network", "fix": None}}, "not assessed: no network"),
    ],
)
def test_criterion_label(changes: dict[str, object], label: str) -> None:
    assert terminal._criterion_label(criterion(**changes)) == label


def test_each_fix_is_given_once() -> None:
    install = criterion(reason={"text": "gitleaks is not installed", "fix": "Install it"})
    no_fix = criterion(reason={"text": "osv-scanner failed", "fix": None})
    shown: set[str] = set()

    fixes = [terminal._first_fix(c, shown) for c in (install, no_fix, install, criterion())]

    assert fixes == ["Install it", None, None, None]


@pytest.mark.parametrize(
    ("value", "places", "shown"),
    [(38.4, 0, "38"), (0.08, 0, "<1"), (0, 0, "0"), (0.04, 1, "<0.1"), (2.34, 1, "2.3")],
)
def test_points_never_show_a_real_penalty_as_zero(value: float, places: int, shown: str) -> None:
    assert terminal.points(value, places) == shown


@pytest.mark.parametrize(
    ("findings", "message"),
    [(1, "f() is complex"), (2, "f() is complex, and 1 more like it")],
)
def test_a_win_says_how_many_more_findings_it_fixes(findings: int, message: str) -> None:
    assert terminal._win_message({"message": "f() is complex", "findings": findings}) == message


def test_quick_wins_keep_their_columns_when_a_change_is_wide(report: dict[str, Any]) -> None:
    narrow, wide = report["quick_wins"]["fixes"][:2]
    narrow.update(dimension="security", before=30.0, after=100.0, effort="small")
    wide.update(dimension="maintainability", before=99.1, after=99.4, effort="medium")

    lines = terminal.quick_wins(report, 1.5, PLAIN).splitlines()[3:5]

    assert lines[0].index("small") == lines[1].index("medium")
    assert "Maintainability 99.1 → 99.4 medium" in lines[1]


def test_scan_progress_marks_each_criterion_in_rubric_order(evidence: Evidence) -> None:
    written: list[str] = []
    progress = terminal.ScanProgress(load_rubric(), Style(False, 40), written.append)
    progress.start(
        evidence.summary, ["security.secrets", "security.injection", "reliability.test_ratio"]
    )
    opening = "".join(written)

    progress.done("security.injection", True)
    progress.done("reliability.test_ratio", False)
    assert "".join(written) == f"{opening}"  # waits for secrets, which comes first
    progress.done("security.secrets", False)

    lines = "".join(written).removeprefix(opening).splitlines()
    assert opening.splitlines()[1].startswith("shop · Python · ")
    assert opening.endswith("\n\nSecurity ")
    assert lines == ["s." + " " * 23 + "[ 67%]", "Reliability s" + " " * 21 + "[100%]"]
    assert all(len(line) == 40 for line in (f"Security {lines[0]}", lines[1]))


def test_scan_progress_with_nothing_to_assess_shows_only_the_header(evidence: Evidence) -> None:
    written: list[str] = []
    progress = terminal.ScanProgress(load_rubric(), Style(False, 40), written.append)

    progress.start(evidence.summary, [])

    assert "".join(written).endswith("\n\n")


def test_table_progress_gives_each_repository_a_line_as_wide_as_the_table(
    evidence: Evidence,
) -> None:
    written: list[str] = []
    rubric = load_rubric()
    progress = terminal.TableProgress(
        ["shop", "a-much-longer-name"], rubric, Style(True, 20), written.append
    )

    progress.start(evidence.summary, ["security.secrets", "security.injection"])
    progress.done("security.secrets", True)
    progress.done("security.injection", False)

    rule, line = "".join(written).splitlines()
    width = len("a-much-longer-name") + 2 + 7 + 10 * len(rubric.dimensions) + 2 + 8
    assert len(rule) == width
    assert line.startswith("shop \x1b[32m.\x1b[0m\x1b[33ms\x1b[0m ")
    assert line.endswith("[ 50%]")
    assert len(re.sub(r"\x1b\[\d+m", "", line)) == width


def test_after_progress_the_report_does_not_repeat_its_header(report: dict[str, Any]) -> None:
    style = Style(False, 60)

    shown = terminal.overview(report, 1.0, style, opened=True).splitlines()
    wins = terminal.quick_wins(report, 1.0, style, opened=True).splitlines()
    table = terminal.table([report], 1.0, style, opened=True).splitlines()

    assert shown[0] == ""
    assert shown[1].startswith("Security ")
    assert wins[0] == ""
    assert table[0].startswith("repository ")
