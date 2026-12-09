from collections.abc import Callable, Mapping

import pytest

from appraise import practices
from appraise.inventory import Repo
from appraise.model import Assessment
from appraise.rubric import load_rubric

type MakeRepo = Callable[[Mapping[str, str]], Repo]

RUBRIC = load_rubric()
CODE = "x = 1\n" * 100


def penalties(assessment: Assessment | None) -> list[float]:
    assert assessment is not None
    return [finding.penalty for finding in assessment.findings]


def test_no_tests_costs_everything_and_caps_reliability(make_repo: MakeRepo) -> None:
    assessment = practices.test_ratio(make_repo({"app.py": CODE}), RUBRIC)

    assert assessment is not None
    assert assessment.findings[0].cap == "no_tests"
    assert penalties(assessment) == [100]


@pytest.mark.parametrize(("test_lines", "expected"), [(50, []), (80, []), (25, [50]), (10, [80])])
def test_ratio_scales_with_test_code(
    make_repo: MakeRepo, test_lines: int, expected: list[float]
) -> None:
    repo = make_repo({"app.py": CODE, "tests/test_app.py": "x = 1\n" * test_lines})

    assert penalties(practices.test_ratio(repo, RUBRIC)) == pytest.approx(expected)


def test_ratio_needs_source_code(make_repo: MakeRepo) -> None:
    assert practices.test_ratio(make_repo({"README.md": "# Hi\n"}), RUBRIC) is None


def test_ci_runs_tests_automatically(make_repo: MakeRepo) -> None:
    files = {"app.py": CODE, "tests/test_app.py": CODE}
    with_ci = make_repo({**files, ".github/workflows/test.yml": "on: push\n"})

    assessment = practices.automated_testing(with_ci, RUBRIC)

    assert assessment is not None
    assert assessment.summary == "CI configured in .github/workflows/test.yml"
    assert penalties(assessment) == []


def test_tests_without_ci_lose_some_credit(make_repo: MakeRepo) -> None:
    repo = make_repo({"app.py": CODE, "tests/test_app.py": CODE})

    assert penalties(practices.automated_testing(repo, RUBRIC)) == [40]


def test_automated_testing_needs_tests(make_repo: MakeRepo) -> None:
    assert practices.automated_testing(make_repo({"app.py": CODE}), RUBRIC) is None


def test_documentation_counts_readme_agent_file_and_docs(make_repo: MakeRepo) -> None:
    complete = make_repo({"README.md": "# A\n", "AGENTS.md": "x\n", "docs/design.md": "x\n"})

    assessment = practices.documentation(complete, RUBRIC)

    assert assessment.summary == "Found README, agent file, docs"
    assert penalties(assessment) == []


def test_missing_documentation_is_itemised(make_repo: MakeRepo) -> None:
    assessment = practices.documentation(
        make_repo({"app.py": CODE, "sub/README.md": "x\n"}), RUBRIC
    )

    assert assessment.summary == "No documentation found"
    assert penalties(assessment) == [50, 30, 20]


def test_large_files_are_flagged(make_repo: MakeRepo) -> None:
    repo = make_repo({"big.py": "x = 1\n" * 1001, "small.py": CODE, "notes.txt": "x\n" * 5000})

    assessment = practices.context_size(repo, RUBRIC)

    assert assessment is not None
    assert assessment.summary == "1 of 2 code files over 1,000 lines"
    assert [finding.file for finding in assessment.findings] == ["big.py"]


def test_context_size_needs_code(make_repo: MakeRepo) -> None:
    assert practices.context_size(make_repo({"README.md": "# Hi\n"}), RUBRIC) is None


def test_unlocked_dependencies_and_unpinned_actions(make_repo: MakeRepo) -> None:
    sha = "b4ffde65f46336ab88eb53be808477a3936bae11"
    workflow = (
        "jobs:\n  test:\n    steps:\n"
        "      - uses: actions/checkout@v4\n"
        f"      - uses: actions/setup-python@{sha}\n"
        "      - uses: ./local-action\n"
    )
    repo = make_repo(
        {
            "package.json": '{"dependencies": {"left-pad": "1.0.0"}}',
            "web/package.json": '{"devDependencies": {"vite": "5"}}',
            "package-lock.json": "{}",
            "api/pyproject.toml": '[project]\ndependencies = ["fastapi"]\n',
            "tool/pyproject.toml": "[project]\ndependencies = []\n",
            ".github/workflows/test.yml": workflow,
        }
    )

    assessment = practices.supply_chain(repo, RUBRIC)

    assert assessment is not None
    assert assessment.summary == "2 of 5 dependency sources unlocked or unpinned"
    unlocked, unpinned = assessment.findings
    assert (unlocked.file, unlocked.penalty) == ("api/pyproject.toml", 30)
    assert (unpinned.file, unpinned.line, unpinned.penalty) == (".github/workflows/test.yml", 4, 10)
    assert unpinned.message == "actions/checkout@v4 is not pinned to a commit"


def test_supply_chain_needs_dependencies(make_repo: MakeRepo) -> None:
    assert practices.supply_chain(make_repo({"go.mod": "module x\n\ngo 1.24\n"}), RUBRIC) is None


def test_check_practices_skips_checks_with_nothing_to_look_at(make_repo: MakeRepo) -> None:
    criteria = [
        a.criterion for a in practices.check_practices(make_repo({"README.md": "# Hi\n"}), RUBRIC)
    ]

    assert criteria == ["ai_readiness.documentation"]


def test_poetry_and_commented_tables_declare_dependencies(make_repo: MakeRepo) -> None:
    repo = make_repo(
        {
            "pyproject.toml": '[tool.poetry.dependencies]\npython = "^3.12"\nrequests = "*"\n',
            "Cargo.toml": '[dependencies]\n# web\n\naxum = "0.8"\n',
            "bare/pyproject.toml": '[tool.poetry.dependencies]\npython = "^3.12"\n',
        }
    )

    assessment = practices.supply_chain(repo, RUBRIC)

    assert assessment is not None
    assert [f.file for f in assessment.findings] == ["pyproject.toml", "Cargo.toml"]
