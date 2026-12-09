"""How long the repository's own tests take, run the way its developers run them.

Only with ``--run-tests``: running tests runs the repository's code. Each
ecosystem's suite runs from its shallowest manifest, with its usual command,
and a repository with several suites, such as a Python backend and a
JavaScript frontend, runs them all. Nothing is installed: a suite whose
dependencies are missing says how to install them. A suite that fails is
reported too, since tests an agent can't run on their own don't help it.
"""

import json
import subprocess
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath
from time import perf_counter

from appraise.inventory import Repo
from appraise.model import Assessment, Finding, NotAssessed

CRITERION = "ai_readiness.test_speed"
FAST_SECONDS = 60
"""Tests that finish within a minute can run after every change: full marks."""
SLOW_SECONDS = 600
"""Tests that take ten minutes or more earn nothing; they are stopped there."""
FAILING_PENALTY = 50
_NO_TEST_SCRIPT = "no test specified"

type Runner = Callable[[Sequence[str], str], tuple[int, str]]


@dataclass(frozen=True)
class Suite:
    name: str
    command: tuple[str, ...]
    folder: str
    """Where to run it, relative to the repository root."""
    missing: str | None = None
    """Why it can't run yet, and how to fix that, when its dependencies aren't installed."""


def check_test_speed(repo: Repo, runner: Runner | None = None) -> Assessment | NotAssessed | None:
    """Run every suite and time it. None when there is no suite Appraise knows how to run."""
    runner = runner or _run
    suites = find_suites(repo)
    if not suites:
        return None
    if blocked := [suite for suite in suites if suite.missing]:
        reason = "; ".join(f"{s.name} dependencies aren't installed" for s in blocked)
        return NotAssessed(CRITERION, reason, "; ".join(s.missing or "" for s in blocked))
    findings, timings = [], []
    total = 0.0
    for suite in suites:
        started = perf_counter()
        code, output = runner(suite.command, str(repo.root / suite.folder))
        seconds = perf_counter() - started
        total += seconds
        timings.append(f"{suite.name} tests took {seconds:.1f}s")
        if code != 0:
            detail = _last_line(output) or f"exit code {code}"
            message = f"The {suite.name} tests fail when run as they are ({detail})"
            findings.append(
                Finding(
                    CRITERION,
                    message,
                    FAILING_PENALTY,
                    "high",
                    suite.folder or None,
                    effort="medium",
                )
            )
    if total > FAST_SECONDS:
        penalty = min(100.0, 100 * (total - FAST_SECONDS) / (SLOW_SECONDS - FAST_SECONDS))
        message = f"The tests take {total:.0f}s; under {FAST_SECONDS}s lets an agent run them often"
        findings.append(Finding(CRITERION, message, penalty, "medium", effort="large"))
    return Assessment(CRITERION, "measured", "; ".join(timings), tuple(findings))


def find_suites(repo: Repo) -> list[Suite]:
    """The test suites the repository has, one per ecosystem."""
    suites = []
    languages = {file.language for file in repo.code}
    if "Python" in {file.language for file in repo.code if file.is_test}:
        folder = _shallowest(repo, "pyproject.toml", "pytest.ini", "setup.cfg", "tox.ini")
        uv = _join(folder, "uv.lock") in repo.paths
        command = ("uv", "run", "pytest", "-q") if uv else ("python", "-m", "pytest", "-q")
        suites.append(Suite("Python", command, folder))
    manifests = sorted(repo.named("package.json"), key=_depth)
    if script := next((s for m in manifests if (s := _script_suite(repo, m))), None):
        suites.append(script)
    if "Go" in languages and repo.named("go.mod"):
        suites.append(Suite("Go", ("go", "test", "./..."), _shallowest(repo, "go.mod")))
    if "Rust" in languages and repo.named("Cargo.toml"):
        suites.append(Suite("Rust", ("cargo", "test", "--quiet"), _shallowest(repo, "Cargo.toml")))
    return suites


def _script_suite(repo: Repo, manifest: str) -> Suite | None:
    try:
        script = json.loads(repo.read(manifest)).get("scripts", {}).get("test")
    except (ValueError, AttributeError):
        return None
    if not isinstance(script, str) or _NO_TEST_SCRIPT in script:
        return None
    folder = _folder(manifest)
    locks = (("pnpm-lock.yaml", "pnpm"), ("yarn.lock", "yarn"), ("bun.lock", "bun"))
    tool = next((tool for lock, tool in locks if _join(folder, lock) in repo.paths), "npm")
    missing = None
    if not (repo.root / folder / "node_modules").is_dir():
        missing = f"run {tool} install" + (f" in {folder}" if folder else "")
    return Suite("JavaScript", (tool, "test"), folder, missing)


def _shallowest(repo: Repo, *names: str) -> str:
    """The folder of the shallowest of these files, or the root when there's none."""
    found = sorted(repo.named(*names), key=_depth)
    return _folder(found[0]) if found else ""


def _depth(path: str) -> tuple[int, str]:
    return path.count("/"), path


def _folder(path: str) -> str:
    parent = PurePosixPath(path).parent.as_posix()
    return "" if parent == "." else parent


def _join(folder: str, name: str) -> str:
    return f"{folder}/{name}" if folder else name


def _run(command: Sequence[str], folder: str) -> tuple[int, str]:
    try:
        result = subprocess.run(  # noqa: S603  # the suite's own command, asked for with --run-tests
            command,
            cwd=folder,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=SLOW_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return 1, f"stopped after {SLOW_SECONDS // 60} minutes"
    except OSError as error:
        return 1, f"{command[0]} couldn't start: {error.strerror or error}"
    return result.returncode, f"{result.stdout}\n{result.stderr}"


def _last_line(output: str) -> str:
    lines = [line.strip() for line in output.strip().splitlines() if line.strip()]
    return lines[-1][:120] if lines else ""
