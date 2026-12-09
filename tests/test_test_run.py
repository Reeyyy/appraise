import sys
from collections.abc import Callable, Iterator, Mapping, Sequence
from pathlib import Path

import pytest

from appraise import test_run
from appraise.inventory import Repo
from appraise.model import Assessment, NotAssessed
from appraise.test_run import Suite, check_test_speed, find_suites

type MakeRepo = Callable[[Mapping[str, str]], Repo]

PACKAGE = '{"scripts": {"test": "vitest run"}}'


def test_each_ecosystem_runs_its_own_suite_from_its_shallowest_manifest(
    make_repo: MakeRepo,
) -> None:
    repo = make_repo({
        "api/pyproject.toml": "", "api/uv.lock": "", "api/tests/test_a.py": "",
        "api/deep/pyproject.toml": "",
        "web/package.json": PACKAGE, "web/pnpm-lock.yaml": "",
        "other/package.json": '{"scripts": {"test": "echo \\"Error: no test specified\\""}}',
        "broken/package.json": "not json",
        "go.mod": "module x\n", "main.go": "package main\n",
        "Cargo.toml": "", "src/lib.rs": "",
    })  # fmt: skip
    (repo.root / "web" / "node_modules").mkdir()

    assert find_suites(repo) == [
        Suite("Python", ("uv", "run", "pytest", "-q"), "api"),
        Suite("JavaScript", ("pnpm", "test"), "web"),
        Suite("Go", ("go", "test", "./..."), ""),
        Suite("Rust", ("cargo", "test", "--quiet"), ""),
    ]


def test_a_python_project_without_uv_runs_pytest_directly(make_repo: MakeRepo) -> None:
    repo = make_repo({"tests/test_a.py": "", "package.json": PACKAGE})

    assert find_suites(repo) == [
        Suite("Python", ("python", "-m", "pytest", "-q"), ""),
        Suite("JavaScript", ("npm", "test"), "", "run npm install"),
    ]


def test_missing_dependencies_are_installed_by_the_user_not_appraise(make_repo: MakeRepo) -> None:
    repo = make_repo({"web/package.json": PACKAGE, "web/yarn.lock": ""})

    result = check_test_speed(repo, runner=lambda *_: pytest.fail("nothing should run"))

    assert result == NotAssessed(
        test_run.CRITERION, "JavaScript dependencies aren't installed", "run yarn install in web"
    )


def test_without_a_suite_test_speed_is_left_to_judgement(make_repo: MakeRepo) -> None:
    assert check_test_speed(make_repo({"app.py": "x = 1\n"})) is None


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Callable[[float], None]:
    """Make each suite take the given number of seconds."""

    def set_duration(seconds: float) -> None:
        ticks: Iterator[float] = iter(float(i * seconds) for i in range(100))
        monkeypatch.setattr(test_run, "perf_counter", lambda: next(ticks))

    return set_duration


def test_fast_passing_tests_earn_full_marks(
    make_repo: MakeRepo, clock: Callable[[float], None]
) -> None:
    repo = make_repo({"tests/test_a.py": "", "go.mod": "", "a.go": "", "a_test.go": ""})
    clock(2.5)
    ran: list[tuple[Sequence[str], str]] = []

    def runner(command: Sequence[str], folder: str) -> tuple[int, str]:
        ran.append((command, folder))
        return 0, "5 passed\n"

    result = check_test_speed(repo, runner)

    assert result == Assessment(
        test_run.CRITERION, "measured", "Python tests took 2.5s; Go tests took 2.5s"
    )
    assert [folder for _, folder in ran] == [str(repo.root / ""), str(repo.root / "")]


def test_slow_and_failing_tests_lose_points(
    make_repo: MakeRepo, clock: Callable[[float], None]
) -> None:
    repo = make_repo({"api/tests/test_a.py": "", "api/pyproject.toml": ""})
    clock(330)

    result = check_test_speed(repo, lambda *_: (1, "FAILED test_a\n\n1 failed in 330s\n"))

    assert isinstance(result, Assessment)
    failing, slow = result.findings
    assert failing.message == "The Python tests fail when run as they are (1 failed in 330s)"
    assert (failing.penalty, failing.severity, failing.file) == (50, "high", "api")
    assert slow.message == "The tests take 330s; under 60s lets an agent run them often"
    assert slow.penalty == 50


def test_silent_failures_and_very_slow_suites(
    make_repo: MakeRepo, clock: Callable[[float], None]
) -> None:
    repo = make_repo({"tests/test_a.py": ""})
    clock(900)

    result = check_test_speed(repo, lambda *_: (2, ""))

    assert isinstance(result, Assessment)
    failing, slow = result.findings
    assert failing.message == "The Python tests fail when run as they are (exit code 2)"
    assert (failing.file, slow.penalty) == (None, 100)


def test_running_a_suite_reports_its_output_or_why_it_could_not_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert test_run._run([sys.executable, "-c", "print('ok')"], str(tmp_path)) == (0, "ok\n\n")
    code, output = test_run._run(["no-such-runner-anywhere"], str(tmp_path))
    assert code == 1
    assert output.startswith("no-such-runner-anywhere couldn't start: ")
    monkeypatch.setattr(test_run, "SLOW_SECONDS", 0.5)
    slow = [sys.executable, "-c", "import time; time.sleep(5)"]
    assert test_run._run(slow, str(tmp_path)) == (1, "stopped after 0.0 minutes")
