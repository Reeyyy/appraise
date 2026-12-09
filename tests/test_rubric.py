import re
import tomllib
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest

from appraise.model import Finding, Penalty
from appraise.rubric import RubricError, load_rubric, parse_rubric

SOURCE = Path(__file__).parents[1] / "src" / "appraise"

DELETE = object()


def default_data() -> dict[str, Any]:
    text = files("appraise").joinpath("rubric.toml").read_text(encoding="utf-8")
    return tomllib.loads(text)


def change(data: dict[str, Any], path: tuple[str | int, ...], value: object) -> None:
    """Set, or delete with DELETE, the value at a path of keys and list indexes."""
    target: Any = data
    for key in path[:-1]:
        target = target[key]
    if value is DELETE:
        del target[path[-1]]
    else:
        target[path[-1]] = value


def test_default_rubric_loads() -> None:
    rubric = load_rubric()

    assert rubric.version == 5
    assert [dimension.id for dimension in rubric.dimensions] == [
        "security",
        "maintainability",
        "reliability",
        "fit_for_purpose",
        "modernity",
        "ai_readiness",
    ]
    assert set(rubric.profiles) == {
        "general",
        "library",
        "web_service",
        "web_app",
        "cli",
        "infrastructure",
    }
    assert [band.name for band in rubric.bands] == ["green", "yellow", "amber", "red"]
    assert {cap.id for cap in rubric.caps} == {
        "secret_in_code",
        "critical_vulnerability",
        "no_tests",
        "runtime_end_of_life",
    }
    assert dict(rubric.severities) == {"critical": 40, "high": 20, "medium": 8, "low": 3}
    assert rubric.penalties["no_tests"] == Penalty(100, "critical", "no_tests")
    assert rubric.penalties["no_ci"] == Penalty(40, "high")


def test_a_penalty_makes_findings_of_its_kind() -> None:
    finding = (
        load_rubric()
        .penalties["secret_in_code"]
        .finding("security.secrets", "Key", file="a.py", line=3, effort="small")
    )

    assert finding == Finding(
        "security.secrets", "Key", 50, "critical", "a.py", 3, "small", "secret_in_code"
    )


def test_a_severity_has_a_penalty_without_a_cap() -> None:
    assert load_rubric().severity_penalty("high") == Penalty(20, "high")


def test_general_profile_uses_the_design_weights() -> None:
    weights = load_rubric().profiles["general"].weights

    assert dict(weights) == {
        "security": 20,
        "maintainability": 20,
        "reliability": 15,
        "fit_for_purpose": 15,
        "modernity": 15,
        "ai_readiness": 15,
    }


def test_profile_weights_are_read_only() -> None:
    weights: Any = load_rubric().profiles["general"].weights

    with pytest.raises(TypeError):
        weights["security"] = 100


@pytest.mark.parametrize(
    ("score", "band"),
    [
        (0, "red"),
        (39, "red"),
        (40, "amber"),
        (59, "amber"),
        (60, "yellow"),
        (79, "yellow"),
        (80, "green"),
        (100, "green"),
    ],
)
def test_band_for_score(score: int, band: str) -> None:
    assert load_rubric().band_for(score).name == band


def test_band_verdict_names_the_weakest_dimension() -> None:
    assert load_rubric().band_for(65).verdict_for("Security") == "Keep building, watch Security"


@pytest.mark.parametrize("score", [-1, 101])
def test_band_for_rejects_scores_out_of_range(score: int) -> None:
    with pytest.raises(ValueError, match=f"score must be from 0 to 100, got {score}"):
        load_rubric().band_for(score)


def test_loads_a_rubric_from_a_path(tmp_path: Path) -> None:
    text = files("appraise").joinpath("rubric.toml").read_text(encoding="utf-8")
    path = tmp_path / "rubric.toml"
    path.write_text(text.replace("version = 5", "version = 6"), encoding="utf-8")

    assert load_rubric(path).version == 6


def test_invalid_toml_is_reported(tmp_path: Path) -> None:
    path = tmp_path / "rubric.toml"
    path.write_text("version = ", encoding="utf-8")

    with pytest.raises(RubricError, match="rubric is not valid TOML"):
        load_rubric(path)


ALL_MODERNITY = [
    "modernity.runtime_support",
    "modernity.dependency_freshness",
    "modernity.deprecated_apis",
]


@pytest.mark.parametrize(
    ("path", "value", "message"),
    [
        pytest.param(
            ("version",), 0, "version: must be a whole number of at least 1", id="version-zero"
        ),
        pytest.param(
            ("version",), True, "version: must be a whole number of at least 1", id="version-bool"
        ),
        pytest.param(
            ("version",), "1", "version: must be a whole number of at least 1", id="version-text"
        ),
        pytest.param(("extra",), 1, "rubric: unknown extra", id="unknown-key"),
        pytest.param(("caps",), DELETE, "rubric: missing caps", id="missing-key"),
        pytest.param(("bands",), [], "bands: must be a non-empty list of tables", id="bands-empty"),
        pytest.param(
            ("bands",),
            ["green"],
            "bands: must be a non-empty list of tables",
            id="bands-not-tables",
        ),
        pytest.param(
            ("bands", 3, "min"), 10, "bands: one band must start at 0", id="bands-gap-at-zero"
        ),
        pytest.param(
            ("bands", 0, "min"),
            101,
            "bands[0].min: must be a whole number from 0 to 100",
            id="band-too-high",
        ),
        pytest.param(("bands", 1, "min"), 80, "bands: duplicate min '80'", id="band-duplicate-min"),
        pytest.param(
            ("bands", 1, "name"), "green", "bands: duplicate name 'green'", id="band-duplicate-name"
        ),
        pytest.param(
            ("bands", 0, "name"),
            "  ",
            "bands[0].name: must be non-empty text",
            id="band-blank-name",
        ),
        pytest.param(
            ("bands", 0, "colour"), "x", "bands[0]: unknown colour", id="band-unknown-key"
        ),
        pytest.param(
            ("dimensions", 0, "short"),
            "Securities",
            "dimensions.security.short: must be at most 8 characters",
            id="short-too-long",
        ),
        pytest.param(
            ("bands", 1, "verdict"),
            "Watch {strongest}",
            "bands[1].verdict: only {weakest} may be used",
            id="verdict-unknown-placeholder",
        ),
        pytest.param(
            ("bands", 1, "verdict"),
            "Watch {",
            "bands[1].verdict: only {weakest} may be used",
            id="verdict-broken-placeholder",
        ),
        pytest.param(
            ("bands", 1, "verdict"),
            "Watch {weakest.name}",
            "bands[1].verdict: only {weakest} may be used",
            id="verdict-placeholder-attribute",
        ),
        pytest.param(
            ("dimensions", 0, "id"),
            "Security",
            "dimensions[0].id: must be snake_case",
            id="dimension-bad-id",
        ),
        pytest.param(
            ("dimensions", 1, "id"),
            "security",
            "dimensions: duplicate id 'security'",
            id="dimension-duplicate",
        ),
        pytest.param(
            ("dimensions", 0, "question"),
            3,
            "dimensions.security.question: must be non-empty text",
            id="dimension-question",
        ),
        pytest.param(
            ("dimensions", 0, "criteria"),
            [],
            "dimensions.security.criteria: must be a non-empty list",
            id="criteria-empty",
        ),
        pytest.param(
            ("dimensions", 0, "criteria", 0, "weight"),
            5,
            "dimensions.security.criteria: weights must add up to 100, got 85",
            id="criteria-total",
        ),
        pytest.param(
            ("dimensions", 0, "criteria", 0, "weight"),
            0,
            "dimensions.security.criteria.secrets.weight: must be a whole number of at least 1",
            id="criterion-weight-zero",
        ),
        pytest.param(
            ("dimensions", 0, "criteria", 1, "id"),
            "secrets",
            "dimensions.security.criteria: duplicate id 'secrets'",
            id="criterion-duplicate",
        ),
        pytest.param(
            ("profiles", 0, "id"),
            "library",
            "profiles: duplicate id 'library'",
            id="profile-duplicate",
        ),
        pytest.param(
            ("profiles", 0, "id"),
            "default",
            "profiles: must include 'general'",
            id="profile-no-fallback",
        ),
        pytest.param(
            ("profiles", 0, "weights"),
            [1],
            "profiles.general.weights: must be a table",
            id="profile-weights-not-table",
        ),
        pytest.param(
            ("profiles", 0, "weights", "security"),
            DELETE,
            "profiles.general.weights: missing security",
            id="profile-weight-missing",
        ),
        pytest.param(
            ("profiles", 0, "weights", "speed"),
            5,
            "profiles.general.weights: unknown speed",
            id="profile-weight-unknown",
        ),
        pytest.param(
            ("profiles", 0, "weights", "security"),
            25,
            "profiles.general.weights: weights must add up to 100, got 105",
            id="profile-total",
        ),
        pytest.param(
            ("profiles", 0, "weights", "security"),
            0,
            "profiles.general.weights.security: must be a whole number of at least 1",
            id="profile-weight-zero",
        ),
        pytest.param(
            ("profiles", 0, "not_applicable"),
            "security.injection",
            "profiles.general.not_applicable: must be a list",
            id="na-not-list",
        ),
        pytest.param(
            ("profiles", 0, "not_applicable"),
            [1],
            "profiles.general.not_applicable: must be a list",
            id="na-not-text",
        ),
        pytest.param(
            ("profiles", 0, "not_applicable"),
            ["security.unknown"],
            "'security.unknown' is not a known criterion",
            id="na-unknown",
        ),
        pytest.param(
            ("profiles", 0, "not_applicable"),
            ["security.injection", "security.injection"],
            "duplicate reference 'security.injection'",
            id="na-duplicate",
        ),
        pytest.param(
            ("profiles", 0, "not_applicable"),
            ALL_MODERNITY,
            "every criterion of 'modernity' is marked not applicable",
            id="na-whole-dimension",
        ),
        pytest.param(
            ("caps", 0, "dimension"),
            "speed",
            "caps.secret_in_code.dimension: 'speed' is not a known dimension",
            id="cap-unknown-dimension",
        ),
        pytest.param(
            ("caps", 0, "max"),
            -1,
            "caps.secret_in_code.max: must be a whole number from 0 to 100",
            id="cap-out-of-range",
        ),
        pytest.param(
            ("caps", 1, "id"),
            "secret_in_code",
            "caps: duplicate id 'secret_in_code'",
            id="cap-duplicate",
        ),
        pytest.param(
            ("severities", "high"), DELETE, "severities: missing high", id="severity-missing"
        ),
        pytest.param(
            ("severities", "low"),
            0,
            "severities.low: must be a whole number from 1 to 100",
            id="severity-zero",
        ),
        pytest.param(("severities",), [], "severities: must be a table", id="severities-list"),
        pytest.param(
            ("penalties", "no_ci"), DELETE, "penalties: missing no_ci", id="penalty-missing"
        ),
        pytest.param(
            ("penalties", "no_lint"),
            {"points": 5, "severity": "low"},
            "penalties: unknown no_lint",
            id="penalty-unknown",
        ),
        pytest.param(
            ("penalties", "no_ci"), 40, "penalties.no_ci: must be a table", id="penalty-not-table"
        ),
        pytest.param(
            ("penalties", "no_ci", "points"),
            101,
            "penalties.no_ci.points: must be a whole number from 1 to 100",
            id="penalty-too-high",
        ),
        pytest.param(
            ("penalties", "no_ci", "severity"),
            "severe",
            "penalties.no_ci.severity: must be one of critical, high, medium, low",
            id="penalty-unknown-severity",
        ),
        pytest.param(
            ("penalties", "no_ci", "effort"),
            "small",
            "penalties.no_ci: unknown effort",
            id="penalty-unknown-key",
        ),
        pytest.param(
            ("penalties", "no_tests", "cap"),
            "no_test",
            "penalties.no_tests.cap: 'no_test' is not a known cap",
            id="penalty-unknown-cap",
        ),
        pytest.param(
            ("penalties", "no_tests", "cap"),
            "",
            "penalties.no_tests.cap: must be non-empty text",
            id="penalty-blank-cap",
        ),
    ],
)
def test_invalid_rubric_is_rejected(
    path: tuple[str | int, ...], value: object, message: str
) -> None:
    data = default_data()
    change(data, path, value)

    with pytest.raises(RubricError) as error:
        parse_rubric(data)

    assert message in str(error.value)


def test_every_cap_a_finding_can_set_is_in_the_rubric() -> None:
    source = "".join(path.read_text(encoding="utf-8") for path in SOURCE.glob("*.py"))
    named = set(re.findall(r'"(\w+)"', source))
    caps = {cap.id for cap in load_rubric().caps}

    assert caps <= named  # every cap is set somewhere, by its exact id
