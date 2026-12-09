"""How far each direct dependency lags its latest release, as deps.dev reports it.

A dependency counts as current within one major version of the latest release,
as the rubric asks. For 0.x versions each minor release is a new line, as
semantic versioning has it. The version in use comes from the lockfile when
there is one, else from the lowest version the manifest allows. Unconstrained
dependencies install the latest release, so they are never behind.
"""

import contextlib
import json
import re
import time
import tomllib
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from http import HTTPStatus
from pathlib import Path, PurePosixPath

from appraise.inventory import Repo
from appraise.model import Assessment, Finding, NotAssessed

CRITERION = "modernity.dependency_freshness"
API = "https://api.deps.dev/v3/systems/{}/packages/{}"
CACHE = Path.home() / ".cache" / "appraise" / "deps.dev"
CACHE_SECONDS = 24 * 60 * 60
WORKERS = 16
MAX_PENALTY = 25
"""The most one dependency can cost, however few there are."""

_VERSION = re.compile(r"v?(\d+)(?:\.(\d+))?(?:\.[0-9A-Za-z]+)*")
_REQUIREMENT = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)(?:\[[^\]]*\])?\s*([^;#]*)")
_GO_REQUIRE = re.compile(r"^\s*(?:require\s+)?([\w.~/-]+\.[\w.~/-]+)\s+(v[\w.+-]+)(\s*//.*)?$")

type Latest = Callable[[str, str], str | None]


@dataclass(frozen=True)
class Dependency:
    system: str
    """As deps.dev names it: pypi, npm, cargo or go."""
    name: str
    version: str | None
    """The version in use, or None when any version may be installed."""
    manifest: str


class UnreachableError(Exception):
    """deps.dev couldn't be reached at all."""


def fetch_latest(system: str, name: str) -> str | None:
    """The latest release of a package, cached on disk for a day; None if deps.dev has none."""
    quoted = urllib.parse.quote(name, safe="")
    cache = CACHE / system / f"{quoted}.json"
    if cache.exists() and time.time() - cache.stat().st_mtime < CACHE_SECONDS:
        return _default(json.loads(cache.read_text(encoding="utf-8")))
    url = API.format(system, quoted)
    request = urllib.request.Request(url, headers={"User-Agent": "appraise"})  # noqa: S310
    try:
        with urllib.request.urlopen(request, timeout=10) as response:  # noqa: S310  # fixed https URL
            data = json.load(response)
    except urllib.error.HTTPError as error:
        if error.code == HTTPStatus.NOT_FOUND:  # a private or unpublished package
            return None
        raise
    with contextlib.suppress(OSError):  # the cache only saves time; never fail for it
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps(data), encoding="utf-8")
    return _default(data)


def _default(data: dict[str, object]) -> str | None:
    versions = data.get("versions")
    if not isinstance(versions, list):
        return None
    latest = next((v for v in versions if isinstance(v, dict) and v.get("isDefault")), None)
    return str(latest["versionKey"]["version"]) if latest else None


def check_freshness(repo: Repo, latest: Latest | None = None) -> Assessment | NotAssessed | None:
    """Assess dependency age, or say why it couldn't be. None without any dependencies."""
    latest = latest or fetch_latest
    dependencies = list(_unique(direct_dependencies(repo)))
    if not dependencies:
        return None
    try:
        releases = _lookup(dependencies, latest)
    except UnreachableError:
        return NotAssessed(
            CRITERION, "couldn't reach deps.dev to check the dependencies", "Connect and scan again"
        )
    checked = [(d, newest) for d, newest in releases.items() if newest is not None]
    if not checked:
        return None
    penalty = min(MAX_PENALTY, 200 / len(checked))
    findings = []
    for dependency, newest in checked:
        behind = lines_behind(dependency.version, newest)
        if behind > 1:
            kind = "major" if newest.lstrip("v").split(".")[0] != "0" else "minor"
            used = f"{dependency.name} {dependency.version}"
            message = f"{used} is {behind} {kind} versions behind {newest}"
            line = _line_naming(repo.read(dependency.manifest), dependency.name)
            findings.append(
                Finding(CRITERION, message, penalty, "medium", dependency.manifest, line, "medium")
            )
    summary = (
        f"{len(findings)} of {len(checked)} direct dependencies more than a major version behind"
    )
    return Assessment(CRITERION, "measured", summary, tuple(findings))


def _lookup(dependencies: list[Dependency], latest: Latest) -> dict[Dependency, str | None]:
    """Each dependency's latest release, side by side. Raises UnreachableError if none came back."""

    def one(dependency: Dependency) -> OSError | str | None:
        try:
            return latest(dependency.system, dependency.name)
        except OSError as error:
            return error
        except (ValueError, KeyError, TypeError):
            return None

    with ThreadPoolExecutor(WORKERS) as pool:
        answers = dict(zip(dependencies, pool.map(one, dependencies), strict=True))
    if all(isinstance(answer, OSError) for answer in answers.values()):
        raise UnreachableError
    return {d: None if isinstance(a, OSError) else a for d, a in answers.items()}


def lines_behind(used: str | None, newest: str) -> int:
    """How many release lines separate two versions: majors, or minors below 1.0."""
    old, new = _line(used), _line(newest)
    if used is None or old is None or new is None:
        return 0
    if new[0] > 0:
        return new[0] - old[0]
    return new[1] - old[1]


def _line(version: str | None) -> tuple[int, int] | None:
    match = _VERSION.search(version or "")
    return (int(match.group(1)), int(match.group(2) or 0)) if match else None


def _unique(dependencies: Iterator[Dependency]) -> Iterator[Dependency]:
    seen = set()
    for dependency in dependencies:
        key = (dependency.system, dependency.name.lower())
        if key not in seen:
            seen.add(key)
            yield dependency


def direct_dependencies(repo: Repo) -> Iterator[Dependency]:
    """Every dependency the repository's manifests name directly, with the version in use."""
    yield from _python_dependencies(repo)
    for path in repo.named("package.json"):
        yield from _package_json(repo, path)
    for path in repo.named("Cargo.toml"):
        locked = _locked_toml(repo, path, ("Cargo.lock",))
        for name, spec in _cargo(repo.read(path)):
            yield Dependency("cargo", name, locked.get(name) or _lowest(spec), path)
    yield from _go_dependencies(repo)


def _python_dependencies(repo: Repo) -> Iterator[Dependency]:
    for path in repo.named("pyproject.toml"):
        locked = _locked_toml(repo, path, ("uv.lock", "poetry.lock"))
        for name, spec in _pyproject(repo.read(path)):
            yield Dependency("pypi", name, locked.get(_pep503(name)) or _lowest(spec), path)
    for path in repo.named("requirements.txt"):
        for line in repo.read(path).splitlines():
            if match := _REQUIREMENT.match(line):
                yield Dependency("pypi", match.group(1), _lowest(match.group(2)), path)


def _go_dependencies(repo: Repo) -> Iterator[Dependency]:
    for path in repo.named("go.mod"):
        for line in repo.read(path).splitlines():
            match = _GO_REQUIRE.match(line)
            if match and "indirect" not in (match.group(3) or ""):
                yield Dependency("go", match.group(1), match.group(2), path)


def _pyproject(text: str) -> Iterator[tuple[str, str]]:
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        return
    project = data.get("project", {})
    groups = data.get("dependency-groups", {})
    listed = [*project.get("dependencies", []), *(i for g in groups.values() for i in g)]
    for item in listed:
        match = _REQUIREMENT.match(item) if isinstance(item, str) else None
        if match:
            yield match.group(1), match.group(2)
    poetry = data.get("tool", {}).get("poetry", {})
    tables = [poetry.get("dependencies", {})]
    tables += [g.get("dependencies", {}) for g in poetry.get("group", {}).values()]
    for table in tables:
        for name, spec in table.items():
            if name != "python":
                yield name, spec if isinstance(spec, str) else str(spec.get("version", ""))


def _package_json(repo: Repo, path: str) -> Iterator[Dependency]:
    try:
        data = json.loads(repo.read(path))
        lock = _package_lock(repo, path)
        fields = [(data.get(field) or {}).items() for field in ("dependencies", "devDependencies")]
    except (ValueError, AttributeError):  # not JSON, or not shaped as npm expects
        return
    for items in fields:
        for name, spec in items:
            if not isinstance(spec, str) or re.match(
                r"(workspace|file|link|git|npm|https?):", spec
            ):
                continue
            yield Dependency("npm", name, lock.get(name) or _lowest(spec), path)


def _package_lock(repo: Repo, manifest: str) -> dict[str, str]:
    lockfile = (PurePosixPath(manifest).parent / "package-lock.json").as_posix()
    if lockfile not in repo.paths:
        return {}
    packages = json.loads(repo.read(lockfile)).get("packages", {})
    return {
        key.removeprefix("node_modules/"): str(entry.get("version"))
        for key, entry in packages.items()
        if key.startswith("node_modules/") and "/node_modules/" not in key
    }


def _cargo(text: str) -> Iterator[tuple[str, str]]:
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        return
    for table in ("dependencies", "dev-dependencies", "build-dependencies"):
        for name, spec in data.get(table, {}).items():
            if isinstance(spec, str):
                yield name, spec
            elif "version" in spec and "path" not in spec and "git" not in spec:
                yield spec.get("package", name), spec["version"]


def _locked_toml(repo: Repo, manifest: str, names: tuple[str, ...]) -> dict[str, str]:
    """Versions from a TOML lockfile beside the manifest or in a folder above, as workspaces do."""
    folder = PurePosixPath(manifest).parent
    for parent in (folder, *folder.parents):
        for name in names:
            lockfile = (parent / name).as_posix()
            if lockfile in repo.paths:
                try:
                    packages = tomllib.loads(repo.read(lockfile)).get("package", [])
                except tomllib.TOMLDecodeError:
                    return {}
                return {_pep503(p["name"]): p["version"] for p in packages if "version" in p}
    return {}


def _line_naming(text: str, name: str) -> int | None:
    """The first line of a manifest that names the dependency."""
    match = re.search(rf"""(?:^|["'\s])({re.escape(name)})(?=$|["'\s=<>~!^\[@;:])""", text, re.M)
    return text.count("\n", 0, match.start(1)) + 1 if match else None


def _pep503(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _lowest(spec: str) -> str | None:
    """The lowest version a constraint allows, or None when it allows any."""
    match = _VERSION.search(spec)
    return match.group(0) if match and not spec.strip().startswith(("<", "!=")) else None
