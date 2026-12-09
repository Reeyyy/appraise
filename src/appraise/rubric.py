"""The rubric: what is scored, how much each part counts, and how scores are banded.

The default rubric ships as ``rubric.toml`` in this package. Loading validates it
completely, so the rest of Appraise can trust every value it holds.
"""

import re
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path
from types import MappingProxyType
from typing import Any, get_args

from appraise.model import Penalty, Severity

WEIGHT_TOTAL = 100
LOWEST_SCORE = 0
HIGHEST_SCORE = 100
FALLBACK_PROFILE = "general"
SHORT_LENGTH = 8
PENALTIES = frozenset(
    {
        "no_tests",
        "no_ci",
        "no_readme",
        "no_agent_file",
        "no_docs_folder",
        "large_file",
        "unlocked_dependencies",
        "unpinned_action",
        "secret_in_code",
        "secret_in_history",
        "sample_secret",
        "runtime_end_of_life",
        "runtime_minimum_end_of_life",
        "runtime_end_of_life_soon",
        "import_cycle",
        "dead_code",
        "swallowed_error",
        "bare_except",
        "no_linter",
        "lint_not_enforced",
    }
)
"""The kinds of measured finding the checks price from the rubric."""

_ID_PATTERN = re.compile(r"[a-z][a-z0-9_]*")


class RubricError(ValueError):
    """The rubric is malformed. The message says where and why."""


@dataclass(frozen=True)
class Criterion:
    id: str
    name: str
    weight: int


@dataclass(frozen=True)
class Dimension:
    id: str
    name: str
    short: str
    """A label of at most eight characters, for tables."""
    question: str
    criteria: tuple[Criterion, ...]


@dataclass(frozen=True)
class Profile:
    id: str
    name: str
    weights: Mapping[str, int]
    """Weight of each dimension, keyed by dimension id."""
    not_applicable: frozenset[str]
    """Criteria skipped for this profile, as ``"dimension.criterion"``."""


@dataclass(frozen=True)
class Band:
    name: str
    minimum: int
    verdict: str
    """Verdict for an overall score in this band; ``{weakest}`` names the weakest dimension."""

    def verdict_for(self, weakest: str) -> str:
        return self.verdict.format(weakest=weakest)


@dataclass(frozen=True)
class Cap:
    id: str
    description: str
    dimension: str
    maximum: int


@dataclass(frozen=True)
class Rubric:
    version: int
    dimensions: tuple[Dimension, ...]
    profiles: Mapping[str, Profile]
    bands: tuple[Band, ...]
    """Highest minimum first."""
    caps: tuple[Cap, ...]
    severities: Mapping[Severity, int]
    """What a scanned or judged finding costs, by severity."""
    penalties: Mapping[str, Penalty]
    """What each kind of measured finding costs, keyed by the ids in ``PENALTIES``."""

    def severity_penalty(self, severity: Severity) -> Penalty:
        """What a scanned or judged finding of this severity costs."""
        return Penalty(self.severities[severity], severity)

    def band_for(self, score: int) -> Band:
        """Return the colour band a score falls in."""
        if not LOWEST_SCORE <= score <= HIGHEST_SCORE:
            message = f"score must be from {LOWEST_SCORE} to {HIGHEST_SCORE}, got {score}"
            raise ValueError(message)
        return next(band for band in self.bands if score >= band.minimum)


def load_rubric(path: Path | None = None) -> Rubric:
    """Load and validate a rubric file, or the default rubric when no path is given."""
    if path is None:
        text = files("appraise").joinpath("rubric.toml").read_text(encoding="utf-8")
    else:
        text = path.read_text(encoding="utf-8")
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        message = f"rubric is not valid TOML: {error}"
        raise RubricError(message) from error
    return parse_rubric(data)


def parse_rubric(data: Mapping[str, Any]) -> Rubric:
    """Validate parsed rubric data and build a Rubric from it."""
    _check_keys(
        data,
        {"version", "bands", "dimensions", "profiles", "caps", "severities", "penalties"},
        "rubric",
    )
    version = _whole_number(data, "version", "", minimum=1)
    bands = _parse_bands(_tables(data, "bands", ""))
    dimensions = _parse_dimensions(_tables(data, "dimensions", ""))
    by_id = {dimension.id: dimension for dimension in dimensions}
    profiles = _parse_profiles(_tables(data, "profiles", ""), by_id)
    caps = _parse_caps(_tables(data, "caps", ""), by_id)
    severities = _parse_severities(_table(data, "severities", ""))
    penalties = _parse_penalties(_table(data, "penalties", ""), severities, caps)
    return Rubric(version, dimensions, profiles, bands, caps, severities, penalties)


def _parse_bands(tables: list[Mapping[str, Any]]) -> tuple[Band, ...]:
    bands = []
    for index, table in enumerate(tables):
        where = f"bands[{index}]"
        _check_keys(table, {"name", "min", "verdict"}, where)
        name = _text(table, "name", where)
        minimum = _whole_number(table, "min", where, minimum=LOWEST_SCORE, maximum=HIGHEST_SCORE)
        verdict = _text(table, "verdict", where)
        try:
            verdict.format(weakest="")
        except (AttributeError, KeyError, IndexError, ValueError) as error:
            message = f"{where}.verdict: only {{weakest}} may be used as a placeholder"
            raise RubricError(message) from error
        bands.append(Band(name, minimum, verdict))
    _check_unique([band.name for band in bands], "bands", "name")
    _check_unique([str(band.minimum) for band in bands], "bands", "min")
    if all(band.minimum != LOWEST_SCORE for band in bands):
        message = f"bands: one band must start at {LOWEST_SCORE} so every score has a band"
        raise RubricError(message)
    return tuple(sorted(bands, key=lambda band: band.minimum, reverse=True))


def _parse_dimensions(tables: list[Mapping[str, Any]]) -> tuple[Dimension, ...]:
    dimensions = []
    for index, table in enumerate(tables):
        position = f"dimensions[{index}]"
        _check_keys(table, {"id", "name", "short", "question", "criteria"}, position)
        dimension_id = _id(table, position)
        where = f"dimensions.{dimension_id}"
        dimensions.append(
            Dimension(
                id=dimension_id,
                name=_text(table, "name", where),
                short=_short(table, where),
                question=_text(table, "question", where),
                criteria=_parse_criteria(_tables(table, "criteria", where), f"{where}.criteria"),
            )
        )
    _check_unique([dimension.id for dimension in dimensions], "dimensions", "id")
    return tuple(dimensions)


def _short(table: Mapping[str, Any], where: str) -> str:
    short = _text(table, "short", where)
    if len(short) > SHORT_LENGTH:
        message = f"{where}.short: must be at most {SHORT_LENGTH} characters"
        raise RubricError(message)
    return short


def _parse_criteria(tables: list[Mapping[str, Any]], where: str) -> tuple[Criterion, ...]:
    criteria = []
    for index, table in enumerate(tables):
        position = f"{where}[{index}]"
        _check_keys(table, {"id", "name", "weight"}, position)
        criterion_id = _id(table, position)
        criterion_where = f"{where}.{criterion_id}"
        criteria.append(
            Criterion(
                id=criterion_id,
                name=_text(table, "name", criterion_where),
                weight=_whole_number(table, "weight", criterion_where, minimum=1),
            )
        )
    _check_unique([criterion.id for criterion in criteria], where, "id")
    _check_total([criterion.weight for criterion in criteria], where)
    return tuple(criteria)


def _parse_profiles(
    tables: list[Mapping[str, Any]], dimensions: Mapping[str, Dimension]
) -> Mapping[str, Profile]:
    profiles: dict[str, Profile] = {}
    for index, table in enumerate(tables):
        position = f"profiles[{index}]"
        _check_keys(table, {"id", "name", "weights", "not_applicable"}, position)
        profile_id = _id(table, position)
        where = f"profiles.{profile_id}"
        if profile_id in profiles:
            message = f"profiles: duplicate id {profile_id!r}"
            raise RubricError(message)
        profiles[profile_id] = Profile(
            id=profile_id,
            name=_text(table, "name", where),
            weights=_parse_profile_weights(table, where, dimensions),
            not_applicable=_parse_not_applicable(table, where, dimensions),
        )
    if FALLBACK_PROFILE not in profiles:
        message = f"profiles: must include {FALLBACK_PROFILE!r}, used when no other profile fits"
        raise RubricError(message)
    return MappingProxyType(profiles)


def _parse_profile_weights(
    table: Mapping[str, Any], where: str, dimensions: Mapping[str, Dimension]
) -> Mapping[str, int]:
    weights_where = f"{where}.weights"
    weights_table = _table(table, "weights", where)
    _check_keys(weights_table, set(dimensions), weights_where)
    weights = {
        dimension_id: _whole_number(weights_table, dimension_id, weights_where, minimum=1)
        for dimension_id in dimensions
    }
    _check_total(list(weights.values()), weights_where)
    return MappingProxyType(weights)


def _parse_not_applicable(
    table: Mapping[str, Any], where: str, dimensions: Mapping[str, Dimension]
) -> frozenset[str]:
    na_where = f"{where}.not_applicable"
    references = table["not_applicable"]
    if not isinstance(references, list) or not all(isinstance(ref, str) for ref in references):
        message = f"{na_where}: must be a list of 'dimension.criterion' references"
        raise RubricError(message)
    _check_unique(references, na_where, "reference")
    known = {
        f"{dimension.id}.{criterion.id}"
        for dimension in dimensions.values()
        for criterion in dimension.criteria
    }
    for reference in references:
        if reference not in known:
            message = f"{na_where}: {reference!r} is not a known criterion"
            raise RubricError(message)
    for dimension in dimensions.values():
        if all(f"{dimension.id}.{criterion.id}" in references for criterion in dimension.criteria):
            message = f"{na_where}: every criterion of {dimension.id!r} is marked not applicable"
            raise RubricError(message)
    return frozenset(references)


def _parse_caps(
    tables: list[Mapping[str, Any]], dimensions: Mapping[str, Dimension]
) -> tuple[Cap, ...]:
    caps = []
    for index, table in enumerate(tables):
        position = f"caps[{index}]"
        _check_keys(table, {"id", "description", "dimension", "max"}, position)
        cap_id = _id(table, position)
        where = f"caps.{cap_id}"
        dimension = _text(table, "dimension", where)
        if dimension not in dimensions:
            message = f"{where}.dimension: {dimension!r} is not a known dimension"
            raise RubricError(message)
        caps.append(
            Cap(
                id=cap_id,
                description=_text(table, "description", where),
                dimension=dimension,
                maximum=_whole_number(
                    table, "max", where, minimum=LOWEST_SCORE, maximum=HIGHEST_SCORE
                ),
            )
        )
    _check_unique([cap.id for cap in caps], "caps", "id")
    return tuple(caps)


def _parse_severities(table: Mapping[str, Any]) -> Mapping[Severity, int]:
    severities: tuple[Severity, ...] = get_args(Severity)
    _check_keys(table, set(severities), "severities")
    return MappingProxyType(
        {
            severity: _whole_number(table, severity, "severities", minimum=1, maximum=HIGHEST_SCORE)
            for severity in severities
        }
    )


def _parse_penalties(
    table: Mapping[str, Any], severities: Mapping[Severity, int], caps: tuple[Cap, ...]
) -> Mapping[str, Penalty]:
    _check_keys(table, set(PENALTIES), "penalties")
    cap_ids = {cap.id for cap in caps}
    penalties = {}
    for penalty_id in sorted(PENALTIES):
        where = f"penalties.{penalty_id}"
        entry = _table(table, penalty_id, "penalties")
        _check_keys(entry, {"points", "severity"} | ({"cap"} & entry.keys()), where)
        severity = entry["severity"]
        if severity not in severities:
            message = f"{where}.severity: must be one of {', '.join(severities)}"
            raise RubricError(message)
        cap = _text(entry, "cap", where) if "cap" in entry else None
        if cap is not None and cap not in cap_ids:
            message = f"{where}.cap: {cap!r} is not a known cap"
            raise RubricError(message)
        points = _whole_number(entry, "points", where, minimum=1, maximum=HIGHEST_SCORE)
        penalties[penalty_id] = Penalty(points, severity, cap)
    return MappingProxyType(penalties)


def _key_path(where: str, key: str) -> str:
    return f"{where}.{key}" if where else key


def _check_keys(table: Mapping[str, Any], expected: set[str], where: str) -> None:
    missing = expected - table.keys()
    if missing:
        message = f"{where}: missing {', '.join(sorted(missing))}"
        raise RubricError(message)
    unknown = table.keys() - expected
    if unknown:
        message = f"{where}: unknown {', '.join(sorted(unknown))}"
        raise RubricError(message)


def _check_unique(values: list[str], where: str, what: str) -> None:
    seen: set[str] = set()
    for value in values:
        if value in seen:
            message = f"{where}: duplicate {what} {value!r}"
            raise RubricError(message)
        seen.add(value)


def _check_total(weights: list[int], where: str) -> None:
    total = sum(weights)
    if total != WEIGHT_TOTAL:
        message = f"{where}: weights must add up to {WEIGHT_TOTAL}, got {total}"
        raise RubricError(message)


def _tables(table: Mapping[str, Any], key: str, where: str) -> list[Mapping[str, Any]]:
    value = table[key]
    if not isinstance(value, list) or not value or not all(isinstance(v, dict) for v in value):
        message = f"{_key_path(where, key)}: must be a non-empty list of tables"
        raise RubricError(message)
    return value


def _table(table: Mapping[str, Any], key: str, where: str) -> Mapping[str, Any]:
    value = table[key]
    if not isinstance(value, dict):
        message = f"{_key_path(where, key)}: must be a table"
        raise RubricError(message)
    return value


def _text(table: Mapping[str, Any], key: str, where: str) -> str:
    value = table[key]
    if not isinstance(value, str) or not value.strip():
        message = f"{_key_path(where, key)}: must be non-empty text"
        raise RubricError(message)
    return value


def _id(table: Mapping[str, Any], where: str) -> str:
    value = table["id"]
    if not isinstance(value, str) or not _ID_PATTERN.fullmatch(value):
        message = f"{where}.id: must be snake_case, starting with a lowercase letter"
        raise RubricError(message)
    return value


def _whole_number(
    table: Mapping[str, Any],
    key: str,
    where: str,
    *,
    minimum: int,
    maximum: int | None = None,
) -> int:
    value = table[key]
    if (
        isinstance(value, int)
        and not isinstance(value, bool)
        and value >= minimum
        and (maximum is None or value <= maximum)
    ):
        return value
    expected = f"from {minimum} to {maximum}" if maximum is not None else f"of at least {minimum}"
    message = f"{_key_path(where, key)}: must be a whole number {expected}"
    raise RubricError(message)
