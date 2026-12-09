"""Habits in the code: errors swallowed without a word, and tests that check nothing.

An error counts as swallowed when a handler catches everything and does nothing
with it: ``except Exception: pass`` in Python, an empty ``catch`` in JavaScript
or TypeScript, an empty ``if err != nil`` block in Go. A comment in the handler
says the silence is deliberate, so it isn't counted. A narrow handler, such as
``except FileNotFoundError: pass``, is a decision, not an accident, and isn't
counted either. A test checks nothing when it has no assertion of any kind:
no ``assert``, no ``pytest.raises``, no ``expect`` and no assertion helper.
"""

import ast
import re
from collections.abc import Iterator

from appraise.inventory import Repo
from appraise.model import Assessment, Finding
from appraise.parsing import PythonModule, block, line_of, python_modules, scripts
from appraise.rubric import Rubric

ERRORS = "reliability.error_handling"
TESTS = "reliability.test_quality"
EVERYTHING = frozenset({"Exception", "BaseException"})
MAX_TEST_PENALTY = 25
"""The most one empty test can cost, however few tests there are."""

_EMPTY_CATCH = re.compile(r"\bcatch\s*(?:\([^)]*\))?\s*\{\s*\}")
_EMPTY_PROMISE_CATCH = re.compile(
    r"\.catch\(\s*(?:\(\s*\w*\s*\)|\w+)\s*=>\s*(?:\{\s*\}|null|undefined|void 0)\s*\)"
)
_EMPTY_GO_CHECK = re.compile(r"\bif\s+err\s*!=\s*nil\s*\{\s*\}")
_SCRIPT_TEST = re.compile(r"(?:^|[\s;(])(?:it|test)(?:\.\w+)?\(\s*(['\"`])")
_CALLBACK = re.compile(
    r"""[^'"`]*['"`]\s*,\s*(?:async\s+)?(?:function\s*\w*\s*\([^)]*\)|\([^)]*\)\s*=>|\w+\s*=>)\s*\{"""
)
"""From a test's name to the opening brace of its callback, written inline."""
_GO_TEST = re.compile(r"^func\s+(Test\w+)\s*\(\s*\w+\s+\*testing\.T\s*\)\s*\{", re.M)
_SCRIPT_ASSERTION = re.compile(r"\b(?:expect|assert\w*|should|t\.\w+|sinon\.assert)\b|\.should\b")
_GO_ASSERTION = re.compile(
    r"\bt\.(?:Error|Errorf|Fatal|Fatalf|Fail|FailNow|Run)\b|\b(?:assert|require)\."
)
_ASSERTING_CALLS = re.compile(r"^(assert|expect|verify|validate|check|raises|warns|fail)", re.I)


def check_error_handling(repo: Repo, rubric: Rubric) -> Assessment | None:
    """Swallowed errors in the code. None without Python, scripts or Go to read."""
    modules = [m for m in python_modules(repo) if not m.file.is_test]
    found = [s for s in scripts(repo) if not s.file.is_test]
    go = [f for f in repo.code if f.language == "Go" and not f.is_test]
    if not modules and not found and not go:
        return None
    findings: list[Finding] = []
    swallowed, bare = rubric.penalties["swallowed_error"], rubric.penalties["bare_except"]
    for module in modules:
        for handler, everything in _handlers(module):
            if _silent(handler, module) and everything:
                message = (
                    "An error is caught and silently ignored; handle it, log it or let it rise"
                )
                findings.append(
                    _at(swallowed.finding(ERRORS, message, effort="small"), module, handler)
                )
            elif handler.type is None and not _reraises(handler):
                message = "A bare except also catches Ctrl+C and exits; catch Exception instead"
                findings.append(_at(bare.finding(ERRORS, message, effort="small"), module, handler))
    for script in found:
        for pattern in (_EMPTY_CATCH, _EMPTY_PROMISE_CATCH):
            for match in pattern.finditer(script.code):
                if match.group(0) == script.text[match.start() : match.end()]:  # no comment inside
                    message = "An empty catch silently ignores an error; handle it or log it"
                    findings.append(
                        swallowed.finding(
                            ERRORS, message, file=script.file.path,
                            line=line_of(script.code, match.start()), effort="small",
                        )
                    )  # fmt: skip
    for file in go:
        text = repo.read(file.path)
        for match in _EMPTY_GO_CHECK.finditer(text):
            message = "An empty if err != nil block ignores the error; handle or return it"
            findings.append(
                swallowed.finding(
                    ERRORS, message, file=file.path, line=line_of(text, match.start()),
                    effort="small",
                )
            )  # fmt: skip
    count = len(findings)
    summary = f"{count} swallowed or over-broad error handler{'s' if count != 1 else ''}"
    return Assessment(ERRORS, "measured", summary, tuple(findings))


def check_test_quality(repo: Repo) -> Assessment | None:
    """Tests without a single assertion. None without tests in Python, scripts or Go."""
    tests = [*_python_tests(repo), *_script_tests(repo), *_go_tests(repo)]
    if not tests:
        return None
    empty = [(name, path, line) for name, path, line, asserts in tests if not asserts]
    penalty = min(MAX_TEST_PENALTY, 200 / len(tests))
    findings = tuple(
        Finding(
            TESTS, f"{name} checks nothing: it has no assertion", penalty, "medium", path, line,
            "small",
        )
        for name, path, line in empty
    )  # fmt: skip
    summary = f"{len(empty)} of {len(tests)} tests have no assertion"
    return Assessment(TESTS, "measured", summary, findings)


def _handlers(module: PythonModule) -> Iterator[tuple[ast.ExceptHandler, bool]]:
    for node in ast.walk(module.tree):
        if isinstance(node, ast.ExceptHandler):
            yield node, node.type is None or bool(_names(node.type) & EVERYTHING)


def _names(node: ast.expr) -> set[str]:
    if isinstance(node, ast.Tuple):
        return {name for element in node.elts for name in _names(element)}
    if isinstance(node, ast.Attribute):
        return {node.attr}
    return {node.id} if isinstance(node, ast.Name) else set()


def _silent(handler: ast.ExceptHandler, module: PythonModule) -> bool:
    """Does nothing at all, and no comment says why."""
    quiet = all(
        isinstance(s, (ast.Pass, ast.Continue))
        or (isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant))
        for s in handler.body
    )
    end = handler.body[-1].end_lineno or handler.lineno
    return quiet and not any("#" in line for line in module.lines[handler.lineno - 1 : end])


def _reraises(handler: ast.ExceptHandler) -> bool:
    return any(isinstance(node, ast.Raise) for node in ast.walk(handler))


def _at(finding: Finding, module: PythonModule, handler: ast.ExceptHandler) -> Finding:
    return Finding(
        finding.criterion, finding.message, finding.penalty, finding.severity,
        module.file.path, handler.lineno, finding.effort, finding.cap,
    )  # fmt: skip


def _python_tests(repo: Repo) -> Iterator[tuple[str, str, int, bool]]:
    for module in python_modules(repo):
        if not module.file.is_test:
            continue
        helpers = {
            node.name
            for node in module.tree.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and _asserts(node, set())
        }
        for node in _test_functions(module.tree.body):
            yield node.name, module.file.path, node.lineno, _asserts(node, helpers)


def _test_functions(body: list[ast.stmt]) -> Iterator[ast.FunctionDef | ast.AsyncFunctionDef]:
    for node in body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith(
            "test"
        ):
            yield node
        elif isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
            yield from _test_functions(node.body)


def _asserts(function: ast.AST, helpers: set[str]) -> bool:
    """Whether a function asserts anything, itself or through a helper that does."""
    for node in ast.walk(function):
        if isinstance(node, (ast.Assert, ast.Raise)):
            return True
        if isinstance(node, ast.Call):
            name = _called(node.func)
            if name and (_ASSERTING_CALLS.match(name) or name in helpers):
                return True
    return False


def _called(func: ast.expr) -> str | None:
    if isinstance(func, ast.Attribute):
        return func.attr
    return func.id if isinstance(func, ast.Name) else None


def _script_tests(repo: Repo) -> Iterator[tuple[str, str, int, bool]]:
    for script in scripts(repo):
        if not script.file.is_test:
            continue
        for match in _SCRIPT_TEST.finditer(script.code):
            callback = _CALLBACK.match(script.code, match.end())
            if not callback:  # a test whose body is defined elsewhere
                continue
            body = block(script.code, callback.end() - 1)
            name = script.code[match.end() : match.end() + 60].split(match.group(1))[0]
            line = line_of(script.code, match.start())
            yield name, script.file.path, line, bool(_SCRIPT_ASSERTION.search(body))


def _go_tests(repo: Repo) -> Iterator[tuple[str, str, int, bool]]:
    for file in repo.code:
        if file.language != "Go" or not file.is_test:
            continue
        text = repo.read(file.path)
        for match in _GO_TEST.finditer(text):
            body = block(text, match.end() - 1)
            yield (
                match.group(1),
                file.path,
                line_of(text, match.start()),
                bool(_GO_ASSERTION.search(body)),
            )
