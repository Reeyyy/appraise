from collections.abc import Callable, Mapping

from appraise.conventions import check_conventions
from appraise.inventory import Repo
from appraise.rubric import load_rubric

type MakeRepo = Callable[[Mapping[str, str]], Repo]

RUBRIC = load_rubric()
CODE = "x = 1\n" * 50


def messages(repo: Repo) -> list[str]:
    assessment = check_conventions(repo, RUBRIC)
    assert assessment is not None
    return [finding.message for finding in assessment.findings]


def test_a_linter_run_by_a_script_ci_calls_is_enforced(make_repo: MakeRepo) -> None:
    repo = make_repo({
        "app.py": CODE,
        "pyproject.toml": "[dependency-groups]\ndev = ['ruff']\n",
        ".github/workflows/check.yml": "steps:\n  - run: uv run scripts/check.py\n",
        "scripts/check.py": "run(['ruff', 'check'])\n",
    })  # fmt: skip

    assessment = check_conventions(repo, RUBRIC)

    assert assessment is not None
    assert assessment.findings == ()
    assert assessment.summary == "Style set and enforced for 1 of 1 main languages"


def test_each_main_language_needs_its_style_set_and_enforced(make_repo: MakeRepo) -> None:
    repo = make_repo({
        "app.py": CODE,
        "ruff.toml": "",
        "web/app.ts": CODE,
        "web/.eslintrc.json": "{}",
        "lib.rb": CODE,
        "tiny.go": "package main\n",
        ".github/workflows/ci.yml": "steps:\n  - run: ./missing.sh\n  - run: pytest\n",
    })  # fmt: skip

    assert messages(repo) == [
        "JavaScript and TypeScript style isn't enforced: run its linter in CI or a pre-commit hook",
        "Python style isn't enforced: run its linter in CI or a pre-commit hook",
        "No linter or formatter set up for Ruby",
    ]


def test_hooks_make_targets_and_package_scripts_enforce_style(make_repo: MakeRepo) -> None:
    repo = make_repo({
        "main.go": CODE,
        "web/app.js": CODE,
        "web/package.json": '{"scripts": {"lint": "eslint ."}, "devDependencies": {"eslint": "9"}}',
        "app.py": CODE,
        "setup.cfg": "[flake8]\n",
        ".github/workflows/ci.yml": "steps:\n  - run: make check\n  - run: npm run lint\n",
        "Makefile": "check:\n\tgo vet ./...\n",
        ".husky/pre-commit": "flake8\n",
    })  # fmt: skip

    assert messages(repo) == []


def test_go_and_rust_bring_their_own_formatters(make_repo: MakeRepo) -> None:
    repo = make_repo({"main.go": CODE, ".pre-commit-config.yaml": "- id: gofmt\n"})

    assert messages(repo) == []


def test_languages_without_known_tools_are_left_to_the_agent(make_repo: MakeRepo) -> None:
    assert check_conventions(make_repo({"init.lua": CODE}), RUBRIC) is None
