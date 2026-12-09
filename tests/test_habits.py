from collections.abc import Callable, Mapping

from appraise import habits
from appraise.inventory import Repo
from appraise.rubric import load_rubric

type MakeRepo = Callable[[Mapping[str, str]], Repo]

RUBRIC = load_rubric()

PYTHON_HANDLERS = """import errors


def load():
    try:
        work()
    except Exception:
        pass
    try:
        work()
    except (ValueError, errors.BaseException):
        "nothing to do"
    try:
        work()
    except Exception:
        pass  # a missing cache is fine
    try:
        work()
    except FileNotFoundError:
        pass
    try:
        work()
    except:
        log()
    try:
        work()
    except:
        raise
    for item in items:
        try:
            work()
        except:
            continue
"""
SCRIPT_HANDLERS = """try { a() } catch {}
try { a() } catch (error) {   }
try { a() } catch (error) { /* offline is fine */ }
try { a() } catch (error) { log(error) }
fetch(url).catch(() => {})
fetch(url).catch(error => null)
fetch(url).catch((error) => report(error))
"""


def test_swallowed_and_over_broad_errors_are_found(make_repo: MakeRepo) -> None:
    repo = make_repo({
        "app/load.py": PYTHON_HANDLERS,
        "web/load.js": SCRIPT_HANDLERS,
        "main.go": "func f() {\n\tif err != nil {\n\t}\n\tif err != nil { return err }\n}\n",
        "tests/test_load.py": "try:\n    x()\nexcept Exception:\n    pass\n",
        "web/load.test.js": "try { a() } catch {}\n",
        "main_test.go": "if err != nil {}\n",
    })  # fmt: skip

    assessment = habits.check_error_handling(repo, RUBRIC)

    assert assessment is not None
    assert [(f.file, f.line, f.penalty) for f in assessment.findings] == [
        ("app/load.py", 7, 10), ("app/load.py", 11, 10), ("app/load.py", 23, 5),
        ("app/load.py", 32, 10),
        ("web/load.js", 1, 10), ("web/load.js", 2, 10), ("web/load.js", 5, 10),
        ("web/load.js", 6, 10), ("main.go", 2, 10),
    ]  # fmt: skip
    assert assessment.summary == "9 swallowed or over-broad error handlers"
    assert assessment.findings[2].message.startswith("A bare except also catches Ctrl+C")


def test_error_handling_needs_code_it_can_read(make_repo: MakeRepo) -> None:
    assert habits.check_error_handling(make_repo({"app.rb": "x\n"}), RUBRIC) is None
    clean = habits.check_error_handling(make_repo({"app.py": "x = 1\n"}), RUBRIC)
    assert clean is not None
    assert clean.summary == "0 swallowed or over-broad error handlers"


PYTHON_TESTS = """import pytest


def checks(value):
    assert value


def test_asserts():
    assert 1


def test_raises():
    with pytest.raises(ValueError):
        int("x")


def test_helper():
    checks(1)


def test_mock(mock):
    mock.assert_called_once()


def test_fails_on_purpose():
    raise AssertionError


def test_nothing():
    run()


class TestGroup:
    def test_method(self):
        self.assertEqual(1, 1)

    def test_empty(self):
        pass


def helper_not_a_test():
    pass
"""
SCRIPT_TESTS = """describe('cart', () => {
  it('adds', () => { expect(add(1)).toBe(1) })
  test("runs", async function () { await run() })
  it.skip(`skips`, done => { assert.ok(true); done() })
  test('elsewhere', namedTest)
  test('nested', () => { if (x) { y() } else { z('}') } })
})
"""
GO_TESTS = """package cart

func TestAdd(t *testing.T) {
\tif add(1) != 1 {
\t\tt.Errorf("wrong")
\t}
}

func TestRun(t *testing.T) {
\trun()
}
"""


def test_tests_without_assertions_are_found(make_repo: MakeRepo) -> None:
    repo = make_repo({
        "tests/test_cart.py": PYTHON_TESTS,
        "web/cart.test.js": SCRIPT_TESTS,
        "cart_test.go": GO_TESTS,
        "app.py": "def test_like_name():\n    pass\n",
        "web/cart.js": "it('is not in a test file', () => {})\n",
    })  # fmt: skip

    assessment = habits.check_test_quality(repo)

    assert assessment is not None
    empty = [(f.message.split()[0], f.file, f.line) for f in assessment.findings]
    assert empty == [
        ("test_nothing", "tests/test_cart.py", 29),
        ("test_empty", "tests/test_cart.py", 37),
        ("runs", "web/cart.test.js", 3),
        ("nested", "web/cart.test.js", 6),
        ("TestRun", "cart_test.go", 9),
    ]
    assert assessment.summary == "5 of 14 tests have no assertion"
    assert assessment.findings[0].message == "test_nothing checks nothing: it has no assertion"
    assert round(assessment.findings[0].penalty, 1) == 14.3


def test_a_few_tests_cost_at_most_a_quarter_each(make_repo: MakeRepo) -> None:
    repo = make_repo({"tests/test_one.py": "def test_one():\n    pass\n"})

    assessment = habits.check_test_quality(repo)

    assert assessment is not None
    assert [f.penalty for f in assessment.findings] == [25]


def test_without_tests_test_quality_is_not_measured(make_repo: MakeRepo) -> None:
    assert habits.check_test_quality(make_repo({"app.py": "x = 1\n"})) is None
