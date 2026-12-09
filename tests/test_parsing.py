from collections.abc import Callable, Mapping

from appraise import parsing
from appraise.inventory import Repo

type MakeRepo = Callable[[Mapping[str, str]], Repo]


def test_python_that_does_not_parse_is_left_out(make_repo: MakeRepo) -> None:
    repo = make_repo({"good.py": "x = 1\n", "bad.py": "def (:\n"})

    assert [m.file.path for m in parsing.python_modules(repo)] == ["good.py"]


def test_script_comments_are_blanked_but_lines_kept(make_repo: MakeRepo) -> None:
    repo = make_repo({"a.js": "a() // note\n/* one\ntwo */ b()\n"})

    (script,) = parsing.scripts(repo)

    assert script.code.splitlines() == ["a()        ", "      ", "       b()"]
    assert parsing.line_of(script.code, script.code.index("b()")) == 3


def test_a_block_ignores_braces_in_strings_and_may_run_to_the_end() -> None:
    code = r"f() { s = '}\'}'; t = `{`; { inner } } after"

    assert parsing.block(code, code.index("{")) == r" s = '}\'}'; t = `{`; { inner } "
    assert parsing.block("{ never closed", 0) == " never closed"
