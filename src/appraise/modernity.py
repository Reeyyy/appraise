"""Whether the runtime a repository targets is still supported, from endoflife.date.

Only the product name (such as ``python``) is sent. Answers are cached for a day.
"""

import contextlib
import json
import re
import time
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path, PurePosixPath
from typing import Any

from appraise.inventory import Repo
from appraise.model import Assessment, Finding, NotAssessed
from appraise.rubric import Rubric

API = "https://endoflife.date/api/v1/products/{}"
CACHE = Path.home() / ".cache" / "appraise" / "endoflife"
CACHE_SECONDS = 24 * 60 * 60
SOON = timedelta(days=183)
"""Support ending within this time costs some points now."""
OFFLINE_FIX = "Check the connection to endoflife.date and scan again"

# File name, endoflife.date product, display name, the version it names, and
# whether that version is only the oldest supported one rather than the one used.
RUNTIME_FILES = (
    (".python-version", "python", "Python", r"^(\d+\.\d+)", False),
    ("pyproject.toml", "python", "Python",
     r"requires-python\s*=\s*['\"](?:[^'\"]*>=\s*|[^'\"\d]*)(\d+\.\d+)", True),
    (".nvmrc", "nodejs", "Node.js", r"^v?(\d+)", False),
    (".node-version", "nodejs", "Node.js", r"^v?(\d+)", False),
    ("package.json", "nodejs", "Node.js", r"\"node\"\s*:\s*\"[^\"\d]*(\d+)", True),
    ("go.mod", "go", "Go", r"^go (\d+\.\d+)", True),
    (".ruby-version", "ruby", "Ruby", r"^(?:ruby-)?(\d+\.\d+)", False),
    ("composer.json", "php", "PHP", r"\"php\"\s*:\s*\"[^\"\d]*(\d+\.\d+)", True),
)  # fmt: skip

type Releases = list[dict[str, Any]]


@dataclass(frozen=True)
class Runtime:
    product: str
    name: str
    cycle: str
    file: str
    minimum: bool = False
    """Whether ``cycle`` is only the oldest version supported, as in ``>=3.10``."""


def detect_runtimes(repo: Repo) -> list[Runtime]:
    """One runtime per product, from the most specific file nearest the root."""
    found: dict[str, Runtime] = {}
    for file_name, product, name, pattern, minimum in RUNTIME_FILES:
        for path in sorted(repo.named(file_name), key=lambda p: (len(PurePosixPath(p).parts), p)):
            if product in found:
                break
            match = re.search(pattern, repo.read(path), re.M)
            if match:
                found[product] = Runtime(product, name, match.group(1), path, minimum)
    return list(found.values())


def fetch_releases(product: str) -> Releases:
    """The product's release cycles, newest first, cached on disk for a day.

    When endoflife.date can't be reached, an older cached answer is better than none.
    """
    cache = CACHE / f"{product}.json"
    if cache.exists() and time.time() - cache.stat().st_mtime < CACHE_SECONDS:
        return _cached(cache)
    url = API.format(product)  # a fixed https URL
    request = urllib.request.Request(url, headers={"User-Agent": "appraise"})  # noqa: S310
    try:
        with urllib.request.urlopen(request, timeout=10) as response:  # noqa: S310
            releases: Releases = json.load(response)["result"]["releases"]
    except OSError:
        if cache.exists():
            return _cached(cache)
        raise
    with contextlib.suppress(OSError):  # the cache only saves time; never fail for it
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps(releases), encoding="utf-8")
    return releases


def check_runtimes(
    repo: Repo, rubric: Rubric, today: date, fetch: Callable[[str], Releases] = fetch_releases
) -> Assessment | NotAssessed | None:
    """Assess runtime support, or say why it couldn't be. None when no runtime is named.

    A runtime that couldn't be checked beside one that could is named in the summary.
    """
    criterion = "modernity.runtime_support"
    findings, summaries, unchecked = [], [], []
    offline = False
    for runtime in detect_runtimes(repo):
        label = f"{runtime.name} {runtime.cycle}"
        try:
            releases = fetch(runtime.product)
            release = next((r for r in releases if r.get("name") == runtime.cycle), None)
            end = _date(release.get("eolFrom")) if release else None
        except OSError:
            unchecked.append(f"couldn't reach endoflife.date to check {label}")
            offline = True
            continue
        except (ValueError, KeyError, TypeError, AttributeError):
            unchecked.append(f"endoflife.date sent an unexpected answer for {label}")
            continue
        if release is None:
            unchecked.append(f"endoflife.date doesn't list {label}")
            continue
        summary, finding = _support(rubric, runtime, bool(release.get("isEol")), end, today)
        summaries.append(summary)
        findings += [finding] if finding else []
    if summaries:
        summary = "; ".join(summaries + unchecked)
        return Assessment(criterion, "measured", summary, tuple(findings))
    if unchecked:
        return NotAssessed(criterion, "; ".join(unchecked), OFFLINE_FIX if offline else None)
    return None


def _cached(path: Path) -> Releases:
    releases: Releases = json.loads(path.read_text(encoding="utf-8"))
    return releases


def _date(text: str | None) -> date | None:
    return date.fromisoformat(text) if text else None


def _support(
    rubric: Rubric, runtime: Runtime, ended: bool, end: date | None, today: date
) -> tuple[str, Finding | None]:
    """What a runtime's support status says, and what it costs, if anything."""
    criterion = "modernity.runtime_support"
    label = f"{runtime.name} {runtime.cycle}"
    gone = f"{label} reached end of life" + (f" on {end}" if end else "")
    if ended and runtime.minimum:
        message = f"{gone} but is still supported; raise the minimum version"
        penalty = rubric.penalties["runtime_minimum_end_of_life"]
        finding = penalty.finding(criterion, message, file=runtime.file)
        return f"{label}+ includes a version past end of life", finding
    if ended:
        penalty = rubric.penalties["runtime_end_of_life"]
        finding = penalty.finding(
            criterion, f"{gone}; upgrade it", file=runtime.file, effort="large"
        )
        return f"{label} past end of life", finding
    until = f"until {end}" if end else ""
    if runtime.minimum:
        return f"{label}+ supported" + (f" ({runtime.cycle} {until})" if end else ""), None
    if end and end - today <= SOON:
        message = f"{label} reaches end of life on {end}; plan the upgrade"
        penalty = rubric.penalties["runtime_end_of_life_soon"]
        return f"{label} supported {until}", penalty.finding(criterion, message, file=runtime.file)
    return f"{label} supported {until}".rstrip(), None
