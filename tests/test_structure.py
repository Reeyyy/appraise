from collections.abc import Callable, Mapping

from appraise import structure
from appraise.inventory import Repo
from appraise.rubric import load_rubric

type MakeRepo = Callable[[Mapping[str, str]], Repo]

RUBRIC = load_rubric()


def test_python_import_cycles_count_only_imports_that_run_on_load(make_repo: MakeRepo) -> None:
    repo = make_repo({
        "src/shop/__init__.py": "",
        "src/shop/cart.py": "from shop import prices\nimport shop.tax as tax\n",
        "src/shop/prices.py": "from . import cart\n",
        "src/shop/tax.py": "try:\n    from .cart import total\nexcept ImportError:\n    pass\n",
        "src/shop/late.py": "def f():\n    from shop import cart\n",
        "src/shop/typed.py": "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n"
                             "    from shop import cart\n",
        "src/shop/api/__init__.py": "from ..cart import total\nfrom .. import tax\n",
        "src/shop/api/view.py": "import json\nfrom shop.api import routes\n"
                                "with open('x') as f:\n    from . import routes\n",
        "src/shop/api/routes.py": "class R:\n    from shop.api import view\n",
        "scripts/tool.py": "import shop.nothing.here\nfrom os import path\n",
        "src/shop/cond.py": "import sys, typing\nif sys.version_info > (3,):\n"
                            "    from shop import cart\nif typing.TYPE_CHECKING:\n"
                            "    from shop import tax\n",
        "broken.py": "def (:\n",
    })  # fmt: skip

    assessment = structure.check_coupling(repo, RUBRIC)

    assert assessment is not None
    assert assessment.summary == "2 import cycles among 11 modules"
    assert [f.message for f in assessment.findings] == [
        "Import cycle: routes.py ↔ view.py",
        "Import cycle: cart.py ↔ prices.py ↔ tax.py",
    ]
    assert assessment.findings[0].file == "src/shop/api/routes.py"


def test_script_import_cycles_resolve_relative_paths(make_repo: MakeRepo) -> None:
    repo = make_repo({
        "web/a.ts": "import { b } from './b.js'\nimport type { T } from './types'\n",
        "web/b.ts": "export { c } from './lib'\n",
        "web/lib/index.ts": "const a = require('../a')\nimport '../../../outside'\n",
        "web/types.ts": "import { a } from './a'\n",
        "web/d.ts": "import x from './d'\nimport y from './missing'\n",
        "web/e.js": "import { f } from './f'\n", "web/f.js": "import { e } from './e.js'\n",
        "web/g.js": "import { h } from './h'\n", "web/h.js": "import { i } from './i'\n",
        "web/i.js": "import { j } from './j'\n", "web/j.js": "import { k } from './k'\n",
        "web/k.js": "import { g } from './g'\n",
    })  # fmt: skip

    assessment = structure.check_coupling(repo, RUBRIC)

    assert assessment is not None
    assert [f.message for f in assessment.findings] == [
        "Import cycle: a.ts ↔ b.ts ↔ index.ts",
        "Import cycle: e.js ↔ f.js",
        "Import cycle: g.js ↔ h.js ↔ i.js ↔ j.js and 1 more",
    ]
    assert assessment.summary == "3 import cycles among 12 modules"


def test_without_python_or_scripts_coupling_is_left_to_judgement(make_repo: MakeRepo) -> None:
    assert structure.check_coupling(make_repo({"main.go": "package main\n"}), RUBRIC) is None
    assert structure.check_dead_code(make_repo({}), RUBRIC, "cli") is None


def test_one_module_is_not_a_cycle(make_repo: MakeRepo) -> None:
    assessment = structure.check_coupling(make_repo({"app.py": "import app\n"}), RUBRIC)

    assert assessment is not None
    assert assessment.summary == "0 import cycles among 1 modules"


DEAD = {
    "app/main.py": '''"""Uses: used, Widget."""
__all__ = ["exported"]


def used(): ...
def unused(): ...
def _private_unused(): ...
def exported(): ...
def main(): ...
def __getattr__(name): ...
class Widget: ...
class Gadget: ...
@app.route("/")
def index(): ...
x = 1
''',
    "app/conftest.py": "def helper(): ...\n",
    "app/other.py": "def _helper(): ...\n_helper()\n",
    "web/app.test.js": "function setup() {}\n",
    "tests/test_main.py": "def test_thing(): ...\n",
    "web/app.js": "function shown() {}\nexport function api() {}\nconst hidden = () => 1\n"
    "let alsoHidden = async x => x\nconst value = 3\nfunction shownTwice() {}\nshownTwice()\n",
    "README.md": "Call shown() from the browser.\n",
}


def test_names_nothing_refers_to_are_dead_code(make_repo: MakeRepo) -> None:
    assessment = structure.check_dead_code(make_repo(DEAD), RUBRIC, "web_service")

    assert assessment is not None
    assert [(f.message.split()[0], f.file, f.line) for f in assessment.findings] == [
        ("unused", "app/main.py", 6),
        ("_private_unused", "app/main.py", 7),
        ("Gadget", "app/main.py", 12),
        ("hidden", "web/app.js", 3),
        ("alsoHidden", "web/app.js", 4),
    ]
    assert assessment.findings[0].message == "unused is never used; remove it or use it"
    assert assessment.summary == "5 of 10 top-level functions and classes never used"


def test_a_librarys_public_names_are_its_interface(make_repo: MakeRepo) -> None:
    assessment = structure.check_dead_code(make_repo(DEAD), RUBRIC, "library")

    assert assessment is not None
    assert [f.message.split()[0] for f in assessment.findings] == [
        "_private_unused", "hidden", "alsoHidden",
    ]  # fmt: skip
