"""Reports for the terminal, laid out the way pytest lays out a test run.

A full-width rule opens each report, sections are marked with thin rules, and a
final rule in the band's colour sums it up, as pytest's ``N passed in 1.2s`` does.
Everything here renders the JSON report, the same contract ``--json`` prints for
agents and scripts; ``seconds`` is how long scanning and scoring took.
"""

import re
from collections.abc import Callable, Sequence
from typing import Any

from appraise.model import Summary
from appraise.rubric import Rubric
from appraise.scoring import round_score

DEFAULT_WIDTH = 80
MIN_SIDE = 1
"""The fewest characters of rule either side of a title."""
LEADER = 34
"""Names are padded with dots to this width, as pytest pads test names."""
CHANGE_COLUMN = 26
"""The narrowest a quick win's dimension and score change is padded to."""
COLOURS = {"green": "32", "yellow": "33", "amber": "38;5;208", "red": "31"}
ABBREVIATE_FROM = 10_000
"""Line counts from here on show in thousands, as ``42k``."""
WEEK, MONTH = 7, 31
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")

type Report = dict[str, Any]


class Style:
    """ANSI styling for a terminal of a given width, or none when output isn't a terminal."""

    def __init__(self, enabled: bool, width: int = DEFAULT_WIDTH) -> None:
        self.enabled = enabled
        self.width = width

    def band(self, text: str, band: str | None) -> str:
        return self._wrap(text, COLOURS.get(band or ""))

    def bold(self, text: str) -> str:
        return self._wrap(text, "1")

    def dim(self, text: str) -> str:
        return self._wrap(text, "2")

    def rule(self, title: str, line: str = "=", band: str | None = None) -> str:
        """A full-width line with a centred title, bold and in the band's colour if given."""
        label = f" {title} "
        side = (self.width - len(label)) // 2
        if side < MIN_SIDE:  # too long to centre: the title alone, never past the edge
            text = title
        else:
            text = f"{line * side}{label}{line * side}"
            text += line * (self.width - len(text))
        return self.band(self.bold(text), band) if band else text

    def _wrap(self, text: str, code: str | None) -> str:
        return f"\x1b[{code}m{text}\x1b[0m" if self.enabled and code else text


class ScanProgress:
    """Progress while one repository is scanned, laid out as pytest shows a run.

    The opening rule and the repository come first. Then each dimension gets a
    line, with a mark per criterion as it's settled: ``.`` when it was assessed,
    ``s`` when it was skipped. A line ends with how much of the whole scan is done.
    Checks run side by side, so marks appear in rubric order as soon as every
    criterion before them is settled.
    """

    def __init__(self, rubric: Rubric, style: Style, write: Callable[[str], None]) -> None:
        self._rubric, self._style, self._write = rubric, style, write
        self._rows: list[tuple[str, list[str]]] = []
        self._settled: dict[str, bool] = {}
        self._row = self._column = self._shown = 0

    def start(self, summary: Summary, criteria: Sequence[str]) -> None:
        name = self._style.bold(_safe(summary.name))
        self._write(
            f"{self._style.rule('appraise')}\n{name} · {describe(summary, self._rubric)}\n\n"
        )
        for dimension in self._rubric.dimensions:
            mine = [c for c in criteria if c.startswith(f"{dimension.id}.")]
            if mine:
                self._rows.append((dimension.name, mine))
        self._total = sum(len(row) for _, row in self._rows)
        if self._rows:
            self._write(f"{self._rows[0][0]} ")

    def done(self, criterion: str, assessed: bool) -> None:
        self._settled[criterion] = assessed
        while self._row < len(self._rows):
            name, criteria = self._rows[self._row]
            while self._column < len(criteria) and criteria[self._column] in self._settled:
                self._write(_mark(self._settled[criteria[self._column]], self._style))
                self._column += 1
                self._shown += 1
            if self._column < len(criteria):
                return
            self._write(_end(len(name) + 1 + len(criteria), self._shown, self._total, self._style))
            self._row, self._column = self._row + 1, 0
            if self._row < len(self._rows):
                self._write(f"{self._rows[self._row][0]} ")


class TableProgress:
    """Progress while several repositories are scanned: a line each, as pytest shows files."""

    def __init__(
        self, names: Sequence[str], rubric: Rubric, style: Style, write: Callable[[str], None]
    ) -> None:
        width = max(style.width, _table_width(names, len(rubric.dimensions)))
        self._names, self._style, self._write = names, Style(style.enabled, width), write
        self._finished = 0
        self._marks = 0
        write(f"{self._style.rule('appraise')}\n")

    def start(self, summary: Summary, criteria: Sequence[str]) -> None:
        self._write(f"{_safe(summary.name)} ")
        self._marks = len(summary.name) + 1
        self._expected = len(criteria)
        self._settled = 0

    def done(self, criterion: str, assessed: bool) -> None:  # noqa: ARG002  # a mark per criterion
        self._write(_mark(assessed, self._style))
        self._marks += 1
        self._settled += 1
        if self._settled == self._expected:
            self._finished += 1
            self._write(_end(self._marks, self._finished, len(self._names), self._style))


def _table_width(names: Sequence[str], dimensions: int) -> int:
    """How wide the table of several repositories is: a column per dimension, 8 wide."""
    name = max(len("repository"), *map(len, names))
    return len("  ".join(["r" * name, "overall", *["d" * 8] * dimensions, "assessed"]))


def _mark(assessed: bool, style: Style) -> str:
    return style.band(".", "green") if assessed else style.band("s", "yellow")


def _end(used: int, done: int, total: int, style: Style) -> str:
    """The end of a progress line: how far along the whole scan is, at the right edge."""
    percent = f"[{round(100 * done / total):>3}%]"
    return f"{' ' * max(1, style.width - used - len(percent))}{percent}\n"


def describe(summary: Summary, rubric: Rubric) -> str:
    """What the repository is: language, kind, size, age, people and activity.

    The report carries it as ``repository.description``.
    """
    profile = rubric.profiles[summary.profile].name
    kind = f"{summary.framework} {profile.lower()}" if summary.framework else profile.lower()
    parts = [
        summary.language,
        None if summary.profile == "general" and not summary.framework else kind,
        _count(summary.lines, "line"),
        None if summary.age_years is None else f"{_age(summary.age_years)} old",
        None if summary.contributors is None else _plural(summary.contributors, "contributor"),
        None
        if summary.days_since_last_commit is None
        else _activity(summary.days_since_last_commit),
    ]
    return " · ".join(part for part in parts if part)


def overview(report: Report, seconds: float, style: Style, *, opened: bool = False) -> str:
    """The default report: what was scanned, a line per dimension, the top quick wins and notes.

    ``opened`` means scan progress already showed the opening rule and the repository.
    """
    overall, wins = report["overall"], report["quick_wins"]
    lines = [*_header(report, style, opened), *_rows(report["dimensions"], style)]
    if wins["fixes"]:
        weakest = overall["weakest"].replace("_", "-")
        lines += ["", style.rule("quick wins", "-"), *_win_rows(report, style)]
        lines.append(style.dim(f"More: appraise quick-wins · appraise details {weakest}"))
    lines += _notes([*_not_assessed_notes(report["dimensions"]), *report["notes"]], style)
    coverage = "" if overall["coverage"] >= 1 else f" · {overall['coverage']:.0%} assessed"
    band = overall["band"]
    verdict = f"overall {overall['score']} {band.upper()} · {overall['verdict']}{coverage}"
    lines.append(style.rule(f"{verdict} in {seconds:.2f}s", band=band))
    return "\n".join(lines)


def details(
    report: Report, dimension_id: str, seconds: float, style: Style, *, opened: bool = False
) -> str:
    """Every criterion of one dimension, with its findings.

    A criterion that was not assessed says why, and the fix shows under the first one it fixes.
    """
    dimension = next(d for d in report["dimensions"] if d["id"] == dimension_id)
    lines = [*_header(report, style, opened), style.bold(dimension["question"]), ""]
    fixes: set[str] = set()
    for criterion in dimension["criteria"]:
        score = style.band(style.bold(f"{_shown(criterion['score']):>3}"), criterion["band"])
        label = style.dim(f"{criterion['weight']:>3}%  {_safe(_criterion_label(criterion))}")
        lines.append(f"{_leader(criterion['name'])} {score}  {label}")
        if fix := _first_fix(criterion, fixes):
            lines.append(f"    {style.dim(fix)}")
        for finding in criterion["findings"]:
            where = style.dim(_safe(_location(finding["file"], finding["line"])))
            text = f"    -{points(finding['penalty']):<4} {_safe(finding['message'])}  {where}"
            lines.append(text.rstrip())
    lines += _notes(report["notes"], style)
    name, band = dimension["name"], dimension["band"]
    if band:
        cap = dimension["cap"]["description"] if dimension["cap"] else None
        notes = _dimension_notes(cap, dimension["coverage"])
        title = f"{name} {dimension['score']} {band.upper()}" + (f" · {notes}" if notes else "")
    else:
        title = f"{name} -- not assessed"
    lines.append(style.rule(f"{title} in {seconds:.2f}s", band=band))
    return "\n".join(lines)


def quick_wins(report: Report, seconds: float, style: Style, *, opened: bool = False) -> str:
    """The report's quick wins, ranked by points for the effort, and the score with them all."""
    lines = _header(report, style, opened)
    if report["quick_wins"]["fixes"]:
        lines += _win_rows(report, style)
        total = _total(report)
    else:
        lines.append("Nothing found would raise the score.")
        total = "no quick wins"
    return "\n".join([*lines, style.rule(f"{total} in {seconds:.2f}s", band="green")])


def table(reports: Sequence[Report], seconds: float, style: Style, *, opened: bool = False) -> str:
    """Several repositories side by side, one row each."""
    names = [report["repository"]["name"] for report in reports]
    width = max(len("repository"), *map(len, names))
    heads = [
        f"{'repository':<{width}}",
        "overall",
        *(f"{d['short']:>8}" for d in reports[0]["dimensions"]),
        "assessed",
    ]
    header = "  ".join(heads)
    # Rules as wide as the table, as progress drew them before the table was known.
    style = Style(
        style.enabled, max(style.width, _table_width(names, len(reports[0]["dimensions"])))
    )
    lines = [] if opened else [style.rule("appraise")]
    lines.append(style.bold(header))
    for report in reports:
        overall = report["overall"]
        cells = [style.band(f"{_shown(d['score']):>8}", d["band"]) for d in report["dimensions"]]
        score = style.band(style.bold(f"{overall['score']:>7}"), overall["band"])
        assessed = style.dim(f"{overall['coverage']:>8.0%}")
        name = f"{_safe(report['repository']['name']):<{width}}"
        lines.append("  ".join([name, score, *cells, assessed]))
    lowest = min((report["overall"] for report in reports), key=lambda overall: overall["score"])
    title = f"{_plural(len(reports), 'repository', 'repositories')} in {seconds:.2f}s"
    lines.append(style.rule(title, band=lowest["band"]))
    return "\n".join(lines)


def points(value: float, places: int = 0) -> str:
    """Score points to show, never rounding a real penalty or gain down to zero."""
    smallest = 10**-places
    return f"<{smallest:g}" if 0 < value < smallest else f"{value:.{places}f}"


def _header(report: Report, style: Style, opened: bool) -> list[str]:
    """The opening rule, then the repository's name and what it is, unless progress showed them."""
    if opened:
        return [""]
    repository = report["repository"]
    name = style.bold(_safe(repository["name"]))
    return [style.rule("appraise"), f"{name} · {repository['description']}", ""]


def _rows(dimensions: list[dict[str, Any]], style: Style) -> list[str]:
    rows = []
    for dimension in dimensions:
        name, score, band = dimension["name"], dimension["score"], dimension["band"]
        if score is None:
            rows.append(f"{_leader(name)}  {style.dim('-- not assessed')}")
            continue
        cap = dimension["cap"]["description"] if dimension["cap"] else None
        notes = style.dim(_dimension_notes(cap, dimension["coverage"]))
        shown_score = style.band(style.bold(f"{score:>3}"), band)
        label = style.band(f"{(band or '').upper():<6}", band)
        rows.append(f"{_leader(name)} {shown_score} {label}  {notes}".rstrip())
    return rows


def _win_rows(report: Report, style: Style) -> list[str]:
    names = {dimension["id"]: dimension["name"] for dimension in report["dimensions"]}
    fixes = report["quick_wins"]["fixes"]
    changes = [f"{names[fix['dimension']]} {_change(fix['before'], fix['after'])}" for fix in fixes]
    column = max([CHANGE_COLUMN, *map(len, changes)])
    rows = []
    for fix, change in zip(fixes, changes, strict=True):
        gain = style.band(style.bold(f"{'+' + points(fix['gain'], 1):<5}"), "green")
        where = style.dim(_safe(_location(fix["file"], fix["line"])))
        message = _safe(_win_message(fix))
        rows.append(f"{gain} {change:<{column}} {fix['effort']:<7} {message}  {where}")
    return [row.rstrip() for row in rows]


def _win_message(fix: dict[str, Any]) -> str:
    """A quick win's message, saying how many more findings alike it fixes, if any."""
    more = fix["findings"] - 1
    return str(fix["message"]) + (f", and {more} more like it" if more else "")


def _total(report: Report) -> str:
    """What fixing every listed win does to the overall score, even when it rounds the same."""
    wins, before = report["quick_wins"], report["overall"]["score"]
    count = len(wins["fixes"])
    fixes, s = _plural(count, "fix", "fixes"), "s" if count == 1 else ""
    if wins["overall"] > before:
        return f"{fixes} take{s} overall {before} → {wins['overall']}"
    return f"{fixes} add{s} {points(wins['gain'], 1)} to overall {before}"


def _change(before: float | None, after: float | None) -> str:
    """A dimension's score before and after a fix, with a decimal when rounding hides the gain."""
    if before is None or after is None:
        return f"{_shown(None)} → {_shown(None)}"
    if round_score(before) == round_score(after):
        return f"{before:.1f} → {after:.1f}"
    return f"{round_score(before)} → {round_score(after)}"


def _notes(notes: Sequence[str], style: Style) -> list[str]:
    """The notes section: what was skipped and why, if anything was."""
    if not notes:
        return []
    return ["", style.rule("notes", "-"), *(style.dim(_safe(note)) for note in notes)]


def _not_assessed_notes(dimensions: list[dict[str, Any]]) -> list[str]:
    """One line per reason criteria were not assessed, naming them or counting them."""
    names: dict[tuple[str, str | None], list[str]] = {}
    for dimension in dimensions:
        for criterion in dimension["criteria"]:
            if reason := criterion["reason"]:
                names.setdefault((reason["text"], reason["fix"]), []).append(criterion["name"])
    return [
        f"{which[0] if len(which) == 1 else f'{len(which)} criteria'} not assessed: {reason}"
        + (f". {fix}" if fix else "")
        for (reason, fix), which in names.items()
    ]


def _criterion_label(criterion: dict[str, Any]) -> str:
    """What was found for a criterion, or why nothing was."""
    if criterion["summary"]:
        return str(criterion["summary"])
    reason = criterion["reason"]
    status = str(criterion["status"]).replace("_", " ")
    return status + (f": {reason['text']}" if reason else "")


def _first_fix(criterion: dict[str, Any], shown_fixes: set[str]) -> str | None:
    """The fix for why a criterion was not assessed, unless an earlier criterion showed it."""
    reason = criterion["reason"]
    if not reason or not reason["fix"] or reason["fix"] in shown_fixes:
        return None
    shown_fixes.add(reason["fix"])
    return str(reason["fix"])


def _dimension_notes(cap: str | None, coverage: float) -> str:
    """The cap that lowered a dimension and how much of it was assessed, when relevant."""
    notes = [f"capped: {cap.lower()}"] if cap else []
    if coverage < 1:
        notes.append(f"{coverage:.0%} assessed")
    return " · ".join(notes)


def _safe(text: str) -> str:
    """Text from the scanned repository, without control characters that could drive a terminal."""
    return _CONTROL.sub("?", text)


def _leader(name: str) -> str:
    """A name padded with dots, as pytest pads test names before their outcome."""
    return f"{name} {'.' * max(3, LEADER - len(name) - 1)}"


def _shown(score: int | None) -> str:
    """A score, or ``--`` when it wasn't assessed."""
    return "--" if score is None else str(score)


def _location(file: str | None, line: int | None) -> str:
    """Where a finding points: ``path:line``, the path alone, or nothing."""
    return f"{file}:{line}" if file and line else file or ""


def _plural(value: int, noun: str, plural: str | None = None) -> str:
    """``1 fix``, ``3 fixes``: a count with its noun."""
    return f"{value:,} {noun if value == 1 else plural or noun + 's'}"


def _count(value: int, noun: str) -> str:
    return f"{value / 1000:.0f}k {noun}s" if value >= ABBREVIATE_FROM else _plural(value, noun)


def _age(years: float) -> str:
    if years >= 1:
        return _plural(round(years), "yr")
    months = round(years * 12)
    return _plural(months, "month") if months else "under a month"


def _activity(days: int) -> str:
    if days < WEEK:
        return "active this week"
    if days < MONTH:
        return "active this month"
    return f"last commit {_age(days / 365)} ago"
