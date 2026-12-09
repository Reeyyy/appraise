"""Measured maintainability: complexity, function length, duplication and hotspots.

Each criterion tolerates a share of offenders before it reaches 0, and every
offender costs the same, so fixing any one of them earns a predictable gain.
"""

import hashlib
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

import lizard
import lizard_languages

from appraise.inventory import Repo, SourceFile
from appraise.model import Assessment, Finding

COMPLEX = 15
"""Cyclomatic complexity above this is hard to follow and to test; lizard warns from here too."""
LONG = 60
"""Function length, in lines of code, above which a function is doing too much."""
HOT = 10
"""Commits in a year that make a file a hotspot when it is also complex."""
WINDOW = 6
"""Lines that must repeat, in order, to count as duplication."""

TOLERANCE = {
    "maintainability.complexity": 0.20,
    "maintainability.size": 0.15,
    "maintainability.duplication": 0.15,
    "maintainability.hotspots": 0.05,
}
"""Share of functions, lines or files at which a criterion reaches 0."""
MIN_TOLERATED = 3
"""Small repositories still tolerate this many offenders before reaching 0."""

_TRIVIAL = re.compile(r"^(import |from \S+ import |#include |using |use |package |[\W_]*$)")


@dataclass(frozen=True)
class Function:
    file: str
    name: str
    line: int
    length: int
    complexity: int


def measure_functions(repo: Repo, files: Iterable[SourceFile]) -> list[Function]:
    """Every function in the files lizard can read."""
    functions = []
    for file in files:
        if not _readable(file):
            continue
        result = lizard.analyze_file.analyze_source_code(file.path, repo.read(file.path))
        functions += [
            Function(file.path, fn.name, fn.start_line, fn.nloc, fn.cyclomatic_complexity)
            for fn in result.function_list
        ]
    return functions


def unmeasured_languages(repo: Repo) -> list[str]:
    """Languages in the repository that function metrics can't read."""
    return sorted({f.language for f in repo.code if f.language and not _readable(f)})


def _readable(file: SourceFile) -> bool:
    return lizard_languages.get_reader_for(file.path) is not None


def check_metrics(repo: Repo, changes: Mapping[str, int]) -> tuple[Assessment, ...]:
    """Maintainability assessments for the repository's own non-test code."""
    source = [file for file in repo.code if not file.is_test]
    functions = measure_functions(repo, source)
    assessments = [duplication(repo, source)]
    if functions:
        assessments += [complexity(functions), function_length(functions)]
        if changes:
            assessments.append(hotspots(functions, changes, len(source)))
    return tuple(assessment for assessment in assessments if assessment)


def complexity(functions: list[Function]) -> Assessment:
    criterion = "maintainability.complexity"
    offenders = [fn for fn in functions if fn.complexity > COMPLEX]
    offenders.sort(key=lambda fn: -fn.complexity)
    penalty = _penalty(criterion, len(functions))
    findings = tuple(
        Finding(
            criterion,
            f"{fn.name}() has complexity {fn.complexity}",
            penalty,
            "low",
            fn.file,
            fn.line,
        )
        for fn in offenders
    )
    summary = f"{len(findings)} of {len(functions):,} functions have complexity over {COMPLEX}"
    return Assessment(criterion, "measured", summary, findings)


def function_length(functions: list[Function]) -> Assessment:
    criterion = "maintainability.size"
    offenders = [fn for fn in functions if fn.length > LONG]
    offenders.sort(key=lambda fn: -fn.length)
    penalty = _penalty(criterion, len(functions))
    findings = tuple(
        Finding(
            criterion, f"{fn.name}() is {fn.length} lines long", penalty, "low", fn.file, fn.line
        )
        for fn in offenders
    )
    summary = f"{len(findings)} of {len(functions):,} functions are over {LONG} lines"
    return Assessment(criterion, "measured", summary, findings)


def hotspots(functions: list[Function], changes: Mapping[str, int], file_count: int) -> Assessment:
    """Complex code that keeps changing: where bugs are most likely to appear."""
    criterion = "maintainability.hotspots"
    worst: dict[str, Function] = {}
    for fn in functions:
        if fn.complexity <= COMPLEX or changes.get(fn.file, 0) < HOT:
            continue
        current = worst.get(fn.file)
        if current is None or fn.complexity > current.complexity:
            worst[fn.file] = fn
    penalty = _penalty(criterion, file_count)
    findings = tuple(
        Finding(
            criterion,
            f"{changes[fn.file]} changes in a year; {fn.name}() has complexity {fn.complexity}",
            penalty,
            "low",
            fn.file,
            fn.line,
            effort="large",
        )
        for fn in sorted(worst.values(), key=lambda fn: -changes[fn.file])
    )
    summary = f"{len(findings)} of {file_count:,} files are complex and change often"
    return Assessment(criterion, "measured", summary, findings)


@dataclass(frozen=True)
class Block:
    """A run of meaningful lines that repeats code seen earlier."""

    file: str
    first: int
    last: int
    size: int
    """Meaningful lines in the block, not counting blank and trivial ones."""
    origin: str
    """Where the code first appears, as ``path:line``."""


def duplication(repo: Repo, files: list[SourceFile]) -> Assessment | None:
    """Runs of ``WINDOW`` or more meaningful lines that appear earlier in the code."""
    criterion = "maintainability.duplication"
    first_seen: dict[bytes, str] = {}
    blocks: list[Block] = []
    total = 0
    for file in files:
        lines = [
            (number, text)
            for number, line in enumerate(repo.read(file.path).splitlines(), start=1)
            if not _TRIVIAL.match(text := line.strip())
        ]
        total += len(lines)
        repeated: dict[int, str] = {}  # position in lines: where that line first appears
        for start in range(len(lines) - WINDOW + 1):
            window = "\n".join(text for _, text in lines[start : start + WINDOW])
            key = hashlib.blake2b(window.encode()).digest()
            here = f"{file.path}:{lines[start][0]}"
            origin = first_seen.setdefault(key, here)
            if origin != here:
                for position in range(start, start + WINDOW):
                    repeated.setdefault(position, origin)
        blocks += [
            Block(file.path, lines[run[0]][0], lines[run[-1]][0], len(run), repeated[run[0]])
            for run in _runs(sorted(repeated))
        ]
    if not total:
        return None
    per_line = _penalty(criterion, total)
    findings = tuple(
        Finding(
            criterion,
            f"Lines {block.first}-{block.last} repeat {block.origin}",
            block.size * per_line,
            "low",
            block.file,
            block.first,
        )
        for block in blocks
    )
    duplicated = sum(block.size for block in blocks)
    summary = f"{duplicated:,} of {total:,} lines repeat code found elsewhere"
    return Assessment(criterion, "measured", summary, findings)


def _runs(numbers: list[int]) -> list[list[int]]:
    """Split sorted numbers into runs of consecutive ones."""
    runs: list[list[int]] = []
    for number in numbers:
        if runs and number == runs[-1][-1] + 1:
            runs[-1].append(number)
        else:
            runs.append([number])
    return runs


def _penalty(criterion: str, total: int) -> float:
    """What one offender costs, so that the tolerated share of them reaches 0."""
    return 100 / max(MIN_TOLERATED, TOLERANCE[criterion] * total)
