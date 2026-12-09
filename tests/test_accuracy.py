"""End-to-end accuracy: plant known problems, scan, and check they are found and scored.

Each case is a small repository with one deliberate problem. A clean baseline
must score well, and each planted problem must lower exactly the dimension it
belongs to.
"""

from collections.abc import Mapping
from pathlib import Path

import pytest

from appraise.rubric import load_rubric
from appraise.scan import scan
from appraise.scoring import Scores, score

RUBRIC = load_rubric()

TANGLED = "def tangled(x: int) -> int:\n" + "".join(
    f"    if x == {i}:\n        return {i}\n" for i in range(24)
) + "    return 0\n"  # fmt: skip
COPIED = "".join(f"    total = total + order.item_{i}.price\n" for i in range(12))

CLEAN = {
    "README.md": "# Shop\n\nA small shop.\n",
    "AGENTS.md": "Run the tests with pytest.\n",
    "docs/design.md": "# Design\n",
    "pyproject.toml": '[project]\nname = "shop"\ndependencies = ["requests"]\n\n[tool.ruff]\n',
    "uv.lock": "version = 1\n",
    ".github/workflows/test.yml": "on: push\njobs:\n  test:\n    steps:\n"
    "      - uses: actions/checkout@b4ffde65f46336ab88eb53be808477a3936bae11\n"
    "      - run: ruff check\n",
    "shop/cart.py": "def total(items: list[float]) -> float:\n    return sum(items)\n",
    "tests/test_cart.py": "from shop.cart import total\n\n\ndef test_total():\n"
    + "".join(f"    assert total([]) == 0, {i}\n" for i in range(200)),
}
"""Plenty of tests, so planted source code doesn't also lower Reliability."""


def scan_files(root: Path, files: Mapping[str, str]) -> Scores:
    for path, text in files.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text, encoding="utf-8")
    evidence = scan(root, RUBRIC)
    return score(RUBRIC, evidence.summary.profile, evidence.assessments)


def test_a_clean_repository_scores_full_marks_on_what_was_measured(tmp_path: Path) -> None:
    scores = scan_files(tmp_path, CLEAN)

    measured = {d.id: d.score for d in scores.dimensions if d.score is not None}
    assert measured == {"security": 100, "maintainability": 100, "reliability": 100,
                        "ai_readiness": 100}  # fmt: skip


@pytest.mark.parametrize(
    ("planted", "dimension", "highest"),
    [
        pytest.param({"tests/test_cart.py": None}, "reliability", 30, id="no-tests"),
        pytest.param({"uv.lock": None}, "security", 75, id="unlocked-dependencies"),
        pytest.param(
            {
                ".github/workflows/test.yml": "jobs:\n  t:\n    steps:\n      - uses: a/b@v1\n"
                "      - run: ruff check\n"
            },
            "security",
            90,
            id="unpinned-action",
        ),
        pytest.param({"shop/rules.py": TANGLED}, "maintainability", 93, id="complex-function"),
        pytest.param(
            {
                "shop/a.py": f"def a(total: float, order: object) -> None:\n{COPIED}",
                "shop/b.py": f"def b(total: float, order: object) -> None:\n{COPIED}",
            },
            "maintainability",
            95,
            id="duplicated-code",
        ),
        pytest.param({"AGENTS.md": None, "docs/design.md": None}, "ai_readiness", 90, id="no-docs"),
        pytest.param(
            {"shop/cart.py": "def total(items):\n    return sum(items)\n"},
            "ai_readiness",
            85,
            id="untyped-code",
        ),
        pytest.param(
            {"pyproject.toml": '[project]\nname = "shop"\n'}, "ai_readiness", 90, id="no-linter"
        ),
        pytest.param(
            {
                "shop/save.py": "def save() -> None:\n    try:\n        total([])\n"
                "    except Exception:\n        pass\n"
            },
            "reliability",
            98,
            id="swallowed-error",
        ),
        pytest.param(
            {
                "tests/test_more.py": "".join(
                    f"def test_{i}() -> None:\n    total([])\n\n\n" for i in range(3)
                )
            },
            "reliability",
            85,
            id="tests-without-assertions",
        ),
        pytest.param(
            {
                "shop/a.py": "from shop import b\n",
                "shop/b.py": "from shop import a\n",
                "shop/__init__.py": "",
            },
            "maintainability",
            97,
            id="import-cycle",
        ),
        pytest.param(
            {"shop/unused.py": "def _forgotten() -> None: ...\ndef _lost() -> None: ...\n"},
            "maintainability",
            99,
            id="dead-code",
        ),
        pytest.param(
            {"tests/test_huge.py": "".join(f"x_{i} = {i}\n" for i in range(1500))},
            "ai_readiness",
            99,
            id="huge-file",
        ),
    ],
)
def test_each_planted_problem_lowers_its_own_dimension(
    tmp_path: Path, planted: Mapping[str, str | None], dimension: str, highest: int
) -> None:
    files = {path: text for path, text in {**CLEAN, **planted}.items() if text is not None}

    scores = scan_files(tmp_path, files)

    lowered = scores.dimension(dimension).score
    assert lowered is not None
    assert lowered <= highest
    others = {d.id: d.score for d in scores.dimensions if d.id != dimension and d.score is not None}
    assert min(others.values()) >= 95, others


def test_scanning_the_same_commit_gives_the_same_scores(tmp_path: Path) -> None:
    files = {**CLEAN, "shop/rules.py": TANGLED}

    runs = {scan_files(tmp_path, files) for _ in range(5)}

    assert len(runs) == 1
