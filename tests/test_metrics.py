from collections.abc import Callable, Mapping

import pytest

from appraise import metrics
from appraise.inventory import Repo
from appraise.metrics import Function

type MakeRepo = Callable[[Mapping[str, str]], Repo]


def branchy(name: str, branches: int) -> str:
    """A Python function with the given cyclomatic complexity."""
    body = "".join(f"    if x == {i}:\n        return {i}\n" for i in range(branches - 1))
    return f"def {name}(x):\n{body}    return 0\n"


def fn(complexity: int = 1, length: int = 5, file: str = "a.py") -> Function:
    return Function(file, "f", 1, length, complexity)


def test_measures_functions_lizard_can_read(make_repo: MakeRepo) -> None:
    repo = make_repo({"a.py": branchy("parse", 3), "main.tf": "x = 1\n"})

    functions = metrics.measure_functions(repo, repo.code)

    assert functions == [Function("a.py", "parse", 1, 6, 3)]


def test_complexity_reaches_zero_at_a_fifth_of_functions() -> None:
    functions = [fn(complexity=16)] * 3 + [fn()] * 12

    assessment = metrics.complexity(functions)

    assert assessment.summary == "3 of 15 functions have complexity over 15"
    assert sum(f.penalty for f in assessment.findings) == pytest.approx(100)


def test_small_repositories_tolerate_a_few_offenders() -> None:
    assessment = metrics.complexity([fn(complexity=16), fn(complexity=30)])

    assert [f.message for f in assessment.findings] == [
        "f() has complexity 30",
        "f() has complexity 16",
    ]
    assert assessment.findings[0].penalty == pytest.approx(100 / 3)


def test_long_functions_are_flagged() -> None:
    assessment = metrics.function_length([fn(length=61), fn(length=60)])

    assert assessment.summary == "1 of 2 functions are over 60 lines"
    assert assessment.findings[0].message == "f() is 61 lines long"


def test_hotspots_are_complex_files_that_change_often() -> None:
    functions = [
        fn(complexity=16, file="hot.py"),
        fn(complexity=25, file="hot.py"),
        fn(complexity=18, file="hot.py"),
        fn(complexity=30, file="calm.py"),
        fn(complexity=2, file="busy.py"),
    ]
    changes = {"hot.py": 10, "calm.py": 9, "busy.py": 50}

    assessment = metrics.hotspots(functions, changes, file_count=100)

    (finding,) = assessment.findings
    assert finding.file == "hot.py"
    assert finding.message == "10 changes in a year; f() has complexity 25"
    assert finding.penalty == pytest.approx(20)


def test_duplication_finds_repeated_blocks_across_blank_lines(make_repo: MakeRepo) -> None:
    block = "".join(f"total = total + item_{i}\n" for i in range(6))
    copy = block.replace("item_2\n", "item_2\n\n")
    repo = make_repo({"a.py": block + "unique_a()\n", "b.py": "import os\n" + copy})

    assessment = metrics.duplication(repo, list(repo.code))

    assert assessment is not None
    (finding,) = assessment.findings
    assert (finding.file, finding.line) == ("b.py", 2)
    assert finding.message == "Lines 2-8 repeat a.py:1"
    assert assessment.summary == "6 of 13 lines repeat code found elsewhere"


def test_duplication_needs_code(make_repo: MakeRepo) -> None:
    repo = make_repo({"a.py": "import os\n"})

    assert metrics.duplication(repo, list(repo.code)) is None


def test_check_metrics_leaves_out_tests_and_skips_hotspots_without_history(
    make_repo: MakeRepo,
) -> None:
    repo = make_repo({"app.py": branchy("run", 2), "tests/test_app.py": branchy("t", 30)})

    assessments = metrics.check_metrics(repo, changes={})

    assert [a.criterion for a in assessments] == [
        "maintainability.duplication",
        "maintainability.complexity",
        "maintainability.size",
    ]
    assert all(not a.findings for a in assessments)
    assert len(metrics.check_metrics(repo, changes={"app.py": 1})) == 4


def test_check_metrics_without_functions(make_repo: MakeRepo) -> None:
    repo = make_repo({"run.sh": "echo hi\n"})

    assert [a.criterion for a in metrics.check_metrics(repo, {})] == ["maintainability.duplication"]
