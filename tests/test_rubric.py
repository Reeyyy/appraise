import tomllib
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest

from appraise.rubric import RubricError, load_rubric, parse_rubric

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

    assert rubric.version == 1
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
        "live_secret",
        "critical_vulnerability",
        "no_tests",
        "runtime_end_of_life",
    }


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


@pytest.mark.parametrize("score", [-1, 101])
def test_band_for_rejects_scores_out_of_range(score: int) -> None:
    with pytest.raises(ValueError, match=f"score must be from 0 to 100, got {score}"):
        load_rubric().band_for(score)


def test_loads_a_rubric_from_a_path(tmp_path: Path) -> None:
    text = files("appraise").joinpath("rubric.toml").read_text(encoding="utf-8")
    path = tmp_path / "rubric.toml"
    path.write_text(text.replace("version = 1", "version = 2"), encoding="utf-8")

    assert load_rubric(path).version == 2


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
            "caps.live_secret.dimension: 'speed' is not a known dimension",
            id="cap-unknown-dimension",
        ),
        pytest.param(
            ("caps", 0, "max"),
            -1,
            "caps.live_secret.max: must be a whole number from 0 to 100",
            id="cap-out-of-range",
        ),
        pytest.param(
            ("caps", 1, "id"), "live_secret", "caps: duplicate id 'live_secret'", id="cap-duplicate"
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
