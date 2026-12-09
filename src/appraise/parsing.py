"""The repository's code, read once and shared by the checks that look inside it.

Python is parsed by Python's own parser, so those checks are exact. JavaScript
and TypeScript are read as text: the checks on them match the common forms of
what they look for and say so.
"""

import ast
import re
import threading
import warnings
from dataclasses import dataclass
from functools import lru_cache

from appraise.inventory import Repo, SourceFile

SCRIPT_LANGUAGES = ("JavaScript", "TypeScript")
_COMMENTS = re.compile(r"//[^\n]*|/\*.*?\*/", re.S)
_lock = threading.Lock()


@dataclass(frozen=True)
class PythonModule:
    file: SourceFile
    tree: ast.Module
    lines: tuple[str, ...]


@dataclass(frozen=True)
class Script:
    """A JavaScript or TypeScript file, with its comments blanked out, line breaks kept."""

    file: SourceFile
    text: str
    code: str


def python_modules(repo: Repo) -> tuple[PythonModule, ...]:
    """Every Python file that parses; one that doesn't is left out of every check."""
    with _lock:
        return _python_modules(repo)


def scripts(repo: Repo) -> tuple[Script, ...]:
    """Every JavaScript and TypeScript file."""
    with _lock:
        return _scripts(repo)


@lru_cache(maxsize=1)  # one repository at a time; parse trees are large
def _python_modules(repo: Repo) -> tuple[PythonModule, ...]:
    modules = []
    for file in repo.code:
        if file.language != "Python":
            continue
        text = repo.read(file.path)
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", SyntaxWarning)  # the code's own invalid escapes
                tree = ast.parse(text, file.path)
        except SyntaxError:
            continue
        modules.append(PythonModule(file, tree, tuple(text.splitlines())))
    return tuple(modules)


@lru_cache(maxsize=1)  # one repository at a time; parse trees are large
def _scripts(repo: Repo) -> tuple[Script, ...]:
    found = []
    for file in repo.code:
        if file.language in SCRIPT_LANGUAGES:
            text = repo.read(file.path)
            code = _COMMENTS.sub(lambda m: re.sub(r"[^\n]", " ", m.group(0)), text)
            found.append(Script(file, text, code))
    return tuple(found)


def line_of(text: str, index: int) -> int:
    return text.count("\n", 0, index) + 1


def block(code: str, opening: int) -> str:
    """The text inside the braces that open at ``opening``, ignoring braces in strings."""
    depth = 0
    quote = None
    for index in range(opening, len(code)):
        char = code[index]
        if quote:
            if char == quote and code[index - 1] != "\\":
                quote = None
        elif char in "\"'`":
            quote = char
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return code[opening + 1 : index]
    return code[opening + 1 :]
