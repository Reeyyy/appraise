from collections.abc import Callable, Mapping

from appraise.inventory import Repo
from appraise.type_coverage import check_type_coverage

type MakeRepo = Callable[[Mapping[str, str]], Repo]

HINTED = """class Cart:
    def __init__(self, items: list[int]):
        self.items = items

    @classmethod
    def empty(cls) -> "Cart":
        return cls([])

    def add(self, item, *more: int, **options) -> None:
        pass


def total(cart):
    return sum(cart.items)
"""


def test_python_is_as_typed_as_its_hints_and_typed_languages_fully(make_repo: MakeRepo) -> None:
    repo = make_repo({
        "shop/cart.py": HINTED,
        "shop/main.go": "package main\n" * 15,
        "shop/ok.py": "def ok() -> None: ...\n",
        "deploy.sh": "echo hi\n" * 100,
        "tests/test_cart.py": "def test_cart(x):\n    pass\n",
    })  # fmt: skip

    assessment = check_type_coverage(repo)

    assert assessment is not None
    (finding,) = assessment.findings
    assert finding.message == "4 of 8 parameters and return types have no type hint"
    assert (finding.file, finding.effort, round(finding.penalty, 1)) == (
        "shop/cart.py",
        "small",
        22.2,
    )
    assert assessment.summary == "78% of the code is typed"


def test_javascript_is_untyped_unless_checked(make_repo: MakeRepo) -> None:
    repo = make_repo({
        "web/app.js": "x()\n" * 30,
        "web/checked.js": "// @ts-check\n" + "x()\n" * 9,
        "web/types.ts": "let x: number = 1\n" * 60,
    })  # fmt: skip

    assessment = check_type_coverage(repo)

    assert assessment is not None
    (finding,) = assessment.findings
    assert (finding.file, finding.penalty, finding.effort) == ("web/app.js", 30, "large")
    assert assessment.summary == "70% of the code is typed"
    checked = make_repo({"jsconfig.json": '{"compilerOptions": {"checkJs": true}}'})
    assessment = check_type_coverage(checked)
    assert assessment is not None
    assert assessment.findings == ()


def test_many_missing_hints_take_more_effort(make_repo: MakeRepo) -> None:
    params = ", ".join(f"a{i}" for i in range(12))
    repo = make_repo({"wide.py": f"def wide({params}):\n    pass\n"})

    assessment = check_type_coverage(repo)

    assert assessment is not None
    (finding,) = assessment.findings
    assert (finding.effort, finding.penalty) == ("medium", 100)
    assert assessment.summary == "0% of the code is typed"


def test_python_without_functions_is_fully_typed(make_repo: MakeRepo) -> None:
    assessment = check_type_coverage(make_repo({"settings.py": "DEBUG = False\n"}))

    assert assessment is not None
    assert assessment.summary == "100% of the code is typed"


def test_mostly_code_it_cannot_judge_is_left_to_the_agent(make_repo: MakeRepo) -> None:
    assert check_type_coverage(make_repo({"app.rb": "x\n" * 10, "a.py": "x = 1\n"})) is None
    assert check_type_coverage(make_repo({"deploy.sh": "echo\n"})) is None
