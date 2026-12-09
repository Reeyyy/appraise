"""How the code hangs together: import cycles, and functions nothing uses.

Both read Python exactly and JavaScript or TypeScript by pattern. A cycle counts
only imports that run when a module loads: an import inside a function or under
``TYPE_CHECKING`` defers the dependency, which is how cycles are broken. Code is
dead when its name appears nowhere else in the repository, in code, config or
docs, so anything reached by name from elsewhere is never reported.
"""

import ast
import re
from collections import Counter
from collections.abc import Iterator, Mapping
from pathlib import PurePosixPath

from appraise.inventory import Repo
from appraise.model import Assessment
from appraise.parsing import PythonModule, Script, line_of, python_modules, scripts
from appraise.rubric import Rubric

COUPLING = "maintainability.coupling"
DEAD_CODE = "maintainability.dead_code"
SHOWN_IN_CYCLE = 4
SCRIPT_EXTENSIONS = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs")
HOOK_NAMES = frozenset({"main", "setup", "upgrade", "downgrade", "handler", "lambda_handler"})
"""Functions that frameworks and tools call by name: entry points, migrations, plugin hooks."""
HOOK_FILES = re.compile(r"(^|/)(conftest|setup|conf|manage|noxfile|fabfile)\.py$|(^|/)migrations/")

_IMPORT = re.compile(
    r"""(?:^|[;\s])(?:import|export)\s+(?!type\b)(?:[^'";]*?\sfrom\s*)?['"](\.{1,2}/[^'"]*)['"]"""
    r"""|\brequire\(\s*['"](\.{1,2}/[^'"]*)['"]\s*\)""",
    re.M,
)
_SCRIPT_FUNCTION = re.compile(
    r"^(?:async\s+)?function\*?\s+([A-Za-z_$][\w$]*)"
    r"|^(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s+)?(?:function\b|\([^)]*\)\s*=>|\w+\s*=>)",
    re.M,
)
_WORD = re.compile(r"[A-Za-z_$][\w$]*")


def check_coupling(repo: Repo, rubric: Rubric) -> Assessment | None:
    """Import cycles among the repository's own modules. None without Python or scripts."""
    graph = {**_python_graph(python_modules(repo)), **_script_graph(scripts(repo))}
    if not graph:
        return None
    cycles = sorted(sorted(cycle) for cycle in _cycles(graph) if len(cycle) > 1)
    findings = []
    for cycle in cycles:
        names = [PurePosixPath(path).name for path in cycle[:SHOWN_IN_CYCLE]]
        more = len(cycle) - SHOWN_IN_CYCLE
        shown = " ↔ ".join(names) + (f" and {more} more" if more > 0 else "")
        findings.append(
            rubric.penalties["import_cycle"].finding(
                COUPLING, f"Import cycle: {shown}", file=cycle[0], effort="medium"
            )
        )
    count = len(cycles)
    summary = f"{count} import cycle{'s' if count != 1 else ''} among {len(graph)} modules"
    return Assessment(COUPLING, "measured", summary, tuple(findings))


def check_dead_code(repo: Repo, rubric: Rubric, profile: str) -> Assessment | None:
    """Top-level functions and classes nothing refers to. None without Python or scripts.

    A library's public names are its interface, so only its private ones are checked.
    """
    modules, found = python_modules(repo), scripts(repo)
    if not modules and not found:
        return None
    words = Counter(word for file in repo.files for word in _WORD.findall(repo.read(file.path)))
    defined = [*_python_definitions(modules, profile), *_script_definitions(found)]
    definitions = Counter(name for name, _, _ in defined)
    findings = tuple(
        rubric.penalties["dead_code"].finding(
            DEAD_CODE, f"{name} is never used; remove it or use it", file=path, line=line,
            effort="small",
        )
        for name, path, line in defined
        if words[name] <= definitions[name]
    )  # fmt: skip
    summary = f"{len(findings)} of {len(defined)} top-level functions and classes never used"
    return Assessment(DEAD_CODE, "measured", summary, findings)


def _python_definitions(
    modules: tuple[PythonModule, ...], profile: str
) -> Iterator[tuple[str, str, int]]:
    for module in modules:
        path = module.file.path
        if module.file.is_test or HOOK_FILES.search(path):
            continue
        exported = _all_names(module.tree)
        for node in module.tree.body:
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                continue
            name = node.name
            public = not name.startswith("_")
            if (
                node.decorator_list
                or name.startswith("__")
                or name in HOOK_NAMES
                or name in exported
                or (public and profile == "library")
            ):
                continue
            yield name, path, node.lineno


def _all_names(tree: ast.Module) -> set[str]:
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "__all__" for t in node.targets
        ):
            return {
                e.value
                for e in getattr(node.value, "elts", [])
                if isinstance(e, ast.Constant) and isinstance(e.value, str)
            }
    return set()


def _script_definitions(found: tuple[Script, ...]) -> Iterator[tuple[str, str, int]]:
    """Top-level functions a file doesn't export: nothing outside it can call them."""
    for script in found:
        if script.file.is_test:
            continue
        for match in _SCRIPT_FUNCTION.finditer(script.code):
            name = match.group(1) or match.group(2)
            yield name, script.file.path, line_of(script.code, match.start())


def _python_graph(modules: tuple[PythonModule, ...]) -> dict[str, set[str]]:
    """Each module's path, to the paths of the repository's modules it imports as it loads."""
    files = {m.file.path for m in modules}
    names: dict[str, PythonModule] = {}
    for module in modules:
        names.setdefault(_module_name(module.file.path, files), module)
    graph: dict[str, set[str]] = {}
    for name, module in names.items():
        package = name if module.file.path.endswith("__init__.py") else name.rpartition(".")[0]
        targets = set()
        for imported in _load_time_imports(module.tree.body, package):
            target = _longest(imported, names)
            if target and target is not module:
                targets.add(target.file.path)
        graph[module.file.path] = targets
    return graph


def _module_name(path: str, files: set[str]) -> str:
    """The dotted name Python imports a file by, from the first folder up that isn't a package."""
    file = PurePosixPath(path)
    parts = [] if file.name == "__init__.py" else [file.stem]
    folder = file.parent
    while folder.name and (folder / "__init__.py").as_posix() in files:
        parts.insert(0, folder.name)
        folder = folder.parent
    return ".".join(parts)


def _longest(imported: str, names: Mapping[str, PythonModule]) -> PythonModule | None:
    """The repository module an import loads: the longest leading part of its dotted name."""
    parts = imported.split(".")
    for end in range(len(parts), 0, -1):
        if found := names.get(".".join(parts[:end])):
            return found
    return None


def _load_time_imports(body: list[ast.stmt], package: str) -> Iterator[str]:
    for node in body:
        if isinstance(node, ast.Import):
            yield from (alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = _resolve(node.module or "", node.level, package)
            yield from (f"{base}.{alias.name}" if base else alias.name for alias in node.names)
        elif isinstance(node, ast.If) and not _type_checking(node.test):
            yield from _load_time_imports(node.body + node.orelse, package)
        elif isinstance(node, ast.Try):
            handlers = [s for h in node.handlers for s in h.body]
            yield from _load_time_imports(node.body + handlers + node.finalbody, package)
        elif isinstance(node, (ast.With, ast.ClassDef)):
            yield from _load_time_imports(node.body, package)


def _resolve(module: str, level: int, package: str) -> str:
    if not level:
        return module
    parts = package.split(".") if package else []
    base = parts[: len(parts) - (level - 1)] if level > 1 else parts
    return ".".join([*base, module] if module else base)


def _type_checking(test: ast.expr) -> bool:
    return (isinstance(test, ast.Name) and test.id == "TYPE_CHECKING") or (
        isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING"
    )


def _script_graph(found: tuple[Script, ...]) -> dict[str, set[str]]:
    paths = {script.file.path for script in found}
    graph: dict[str, set[str]] = {}
    for script in found:
        folder = PurePosixPath(script.file.path).parent
        targets = set()
        for match in _IMPORT.finditer(script.code):
            target = _script_target(folder, match.group(1) or match.group(2), paths)
            if target and target != script.file.path:
                targets.add(target)
        graph[script.file.path] = targets
    return graph


def _script_target(folder: PurePosixPath, spec: str, paths: set[str]) -> str | None:
    parts: list[str] = []
    for part in (*folder.parts, *spec.split("/")):
        if part == "..":
            if parts:
                parts.pop()
        elif part not in (".", ""):
            parts.append(part)
    base = "/".join(parts)
    stem = re.sub(r"\.(m|c)?js$", "", base)  # TypeScript imports name the compiled .js
    candidates = [base, *(f"{s}{e}" for s in (base, stem) for e in SCRIPT_EXTENSIONS)]
    candidates += [f"{base}/index{e}" for e in SCRIPT_EXTENSIONS]
    return next((c for c in candidates if c in paths), None)


def _cycles(graph: Mapping[str, set[str]]) -> list[list[str]]:
    """Strongly connected components, by Tarjan's algorithm, without recursion."""
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    stack: list[str] = []
    on_stack: set[str] = set()
    components: list[list[str]] = []
    for start in graph:
        if start in index:
            continue
        work = [(start, iter(sorted(graph[start])))]
        index[start] = low[start] = len(index)
        stack.append(start)
        on_stack.add(start)
        while work:
            node, children = work[-1]
            child = next(children, None)
            if child is None:
                work.pop()
                if work:
                    low[work[-1][0]] = min(low[work[-1][0]], low[node])
                if low[node] == index[node]:
                    component = []
                    while True:
                        member = stack.pop()
                        on_stack.discard(member)
                        component.append(member)
                        if member == node:
                            break
                    components.append(component)
            elif child not in index:
                index[child] = low[child] = len(index)
                stack.append(child)
                on_stack.add(child)
                work.append((child, iter(sorted(graph.get(child, ())))))
            elif child in on_stack:
                low[node] = min(low[node], index[child])
    return components
