"""How much of the code carries types a tool can check.

Statically typed languages, TypeScript included, are typed throughout. Python
is as typed as its hints: each parameter and return type of every function in
the code (tests aside) counts once. JavaScript is untyped unless it's checked
with ``checkJs`` or ``// @ts-check``. Languages whose typing Appraise can't
judge, such as Ruby or PHP, are left to the agent when they make up most of
the code; shell scripts, SQL and infrastructure code don't count either way.
"""

import ast
import re
from collections.abc import Iterator

from appraise.inventory import Repo, SourceFile
from appraise.model import Assessment, Effort, Finding
from appraise.parsing import python_modules

CRITERION = "ai_readiness.type_coverage"
TYPED = frozenset(
    {"C", "C++", "C#", "Dart", "F#", "Go", "Haskell", "Java", "Kotlin", "Objective-C", "OCaml",
     "Rust", "Scala", "Swift", "TypeScript", "Zig"}
)  # fmt: skip
NOT_COUNTED = frozenset({"PowerShell", "SQL", "Shell", "Terraform"})
"""Scripts and declarations, where function types aren't the point."""
MANY_HINTS = 10
_CHECK_JS = re.compile(r'"checkJs"\s*:\s*true')


def check_type_coverage(repo: Repo) -> Assessment | None:
    """The share of the code that's typed. None when Appraise can't judge most of it."""
    source = [f for f in repo.code if not f.is_test and f.language not in NOT_COUNTED]
    python = [f for f in source if f.language == "Python"]
    javascript = [f for f in source if f.language == "JavaScript"]
    typed = sum(f.lines for f in source if f.language in TYPED)
    known = typed + sum(f.lines for f in [*python, *javascript])
    if not known or known < sum(f.lines for f in source) - known:
        return None

    findings = [
        *_python_findings(repo, python, known),
        *_script_findings(repo, javascript, known),
    ]
    coverage = max(0.0, 1 - sum(f.penalty for f in findings) / 100)
    return Assessment(
        CRITERION, "measured", f"{coverage:.0%} of the code is typed", tuple(findings)
    )


def _python_findings(repo: Repo, files: list[SourceFile], known: int) -> Iterator[Finding]:
    """A finding for each file with hints missing, costing its share of the code."""
    wanted = {file.path for file in files}
    counts = {m.file.path: _hints(m.tree) for m in python_modules(repo) if m.file.path in wanted}
    slots = sum(total for _, total in counts.values())
    if not slots:
        return
    share = sum(f.lines for f in files if f.path in counts) / known
    for path, (missing, total) in counts.items():
        if missing:
            message = f"{missing} of {total} parameters and return types have no type hint"
            penalty = 100 * share * missing / slots
            effort: Effort = "small" if missing < MANY_HINTS else "medium"
            yield Finding(CRITERION, message, penalty, "medium", path, effort=effort)


def _script_findings(repo: Repo, files: list[SourceFile], known: int) -> Iterator[Finding]:
    """A finding for each JavaScript file no type checker reads, costing its share of the code."""
    configs = repo.named("tsconfig.json", "jsconfig.json")
    if any(_CHECK_JS.search(repo.read(path)) for path in configs):
        return
    for file in files:
        if not repo.read(file.path).lstrip().startswith("// @ts-check"):
            message = (
                "JavaScript without types; TypeScript, or JSDoc with checkJs, lets tools check it"
            )
            penalty = 100 * file.lines / known
            yield Finding(CRITERION, message, penalty, "medium", file.path, effort="large")


def _hints(tree: ast.Module) -> tuple[int, int]:
    """Parameters and returns without a hint, and in all, over every function in a module."""
    missing = total = 0
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        arguments = node.args
        parameters = [*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs]
        parameters += [a for a in (arguments.vararg, arguments.kwarg) if a]
        if parameters and parameters[0].arg in ("self", "cls"):
            parameters = parameters[1:]
        hints = [p.annotation for p in parameters]
        if node.name != "__init__":
            hints.append(node.returns)
        total += len(hints)
        missing += sum(hint is None for hint in hints)
    return missing, total
