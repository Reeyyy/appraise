"""Which files make up a repository, and what each one is.

Only the repository's own files count: vendored, generated and binary files are
left out, so they can't distort any score.
"""

import os
import re
import stat
import subprocess
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path, PurePosixPath

MAX_FILE_BYTES = 2_000_000
"""Larger files are almost always data or build output, not code."""

MINIFIED_LINE = 200
"""Code whose lines average more characters than this is minified or bundled, not written."""

LANGUAGES = {
    ".c": "C", ".h": "C", ".cc": "C++", ".cpp": "C++", ".cxx": "C++", ".hpp": "C++",
    ".cs": "C#", ".dart": "Dart", ".erl": "Erlang", ".ex": "Elixir", ".exs": "Elixir",
    ".fs": "F#", ".go": "Go", ".groovy": "Groovy", ".hs": "Haskell", ".java": "Java",
    ".js": "JavaScript", ".jsx": "JavaScript", ".mjs": "JavaScript", ".cjs": "JavaScript",
    ".kt": "Kotlin", ".kts": "Kotlin", ".lua": "Lua", ".m": "Objective-C", ".ml": "OCaml",
    ".php": "PHP", ".pl": "Perl", ".py": "Python", ".r": "R", ".rb": "Ruby", ".rs": "Rust",
    ".scala": "Scala", ".sh": "Shell", ".bash": "Shell", ".ps1": "PowerShell", ".sql": "SQL",
    ".svelte": "Svelte", ".swift": "Swift", ".tf": "Terraform", ".ts": "TypeScript",
    ".tsx": "TypeScript", ".vue": "Vue", ".zig": "Zig",
}  # fmt: skip

_SKIPPED_DIRS = {
    "node_modules", "vendor", "third_party", "third-party", "bower_components", ".venv",
    "venv", "site-packages", "__pycache__", "Pods", ".git", ".appraise", ".cache", ".idea",
    ".mypy_cache", ".pytest_cache", ".ruff_cache", ".tox", ".nox",
}  # fmt: skip
"""Vendored code and tool caches, which never count."""
_BUILD_DIRS = {"dist", "build", "target", "out"}
"""Build output when untracked. A tracked folder with one of these names is source, as in Go."""
_GENERATED_NAME = re.compile(r"(\.min\.(js|css)|_pb2\.py|\.pb\.go|\.g\.dart|\.generated\.\w+)$")
_GENERATED_MARKER = re.compile(r"@generated|DO NOT EDIT|Code generated")
"""The markers code generators write, matched exactly so prose about them doesn't count."""
_TEST_PATH = re.compile(
    r"(^|/)(tests?|__tests__|specs?|testing)/"
    r"|(^|/)test_[^/]+\.py$|_test\.(py|go)$|\.(test|spec)\.[jt]sx?$|Tests?\.(java|cs|kt)$"
)

_ASIDE_PATH = re.compile(
    r"(^|/)(tests?|__tests__|specs?|testing|testdata|fixtures?|examples?|samples?|docs?)/"
)


def is_aside(path: str) -> bool:
    """Whether a path is a test, or in a folder of tests, fixtures, examples or docs.

    What's there demonstrates or checks the code rather than shipping with it, so a sample key or
    an example app's shortcuts there aren't the repository's own risks.
    """
    return bool(_ASIDE_PATH.search(path) or _TEST_PATH.search(path))


@dataclass(frozen=True)
class SourceFile:
    path: str
    """Relative to the repository root, with forward slashes."""
    language: str | None
    lines: int
    is_test: bool


@dataclass(frozen=True)
class Repo:
    root: Path
    is_git: bool
    files: tuple[SourceFile, ...]
    """Every file that counts, code or not."""
    git_problem: str | None = None
    """Why git couldn't list the files, when there is a .git folder but git failed."""

    @cached_property
    def code(self) -> tuple[SourceFile, ...]:
        """Files in a known programming language, tests included."""
        return tuple(file for file in self.files if file.language)

    @cached_property
    def paths(self) -> frozenset[str]:
        return frozenset(file.path for file in self.files)

    def read(self, path: str) -> str:
        return (self.root / path).read_text(encoding="utf-8", errors="replace")

    @cached_property
    def _by_name(self) -> dict[str, list[str]]:
        by_name: dict[str, list[str]] = {}
        for path in sorted(self.paths):
            by_name.setdefault(PurePosixPath(path).name, []).append(path)
        return by_name

    def named(self, *names: str) -> list[str]:
        """Paths of files with any of these names, at any depth."""
        return sorted(path for name in names for path in self._by_name.get(name, []))


def load_repo(root: Path) -> Repo:
    """List the repository's own files: tracked files in git, every file otherwise.

    The folder can be a whole repository or a folder inside one. When git can't
    read a repository, for example because it doesn't trust the folder's owner,
    the folder is listed as plain files and the reason is kept.
    """
    root = root.resolve()
    is_root = (root / ".git").exists()
    listed, problem = _git_files(root, is_root)
    if not listed and not is_root:
        listed = None  # an untracked folder inside a repository, such as one in a home folder
    candidates = listed or _all_files(root)  # a new repository may have nothing tracked yet
    files = [file for path in candidates if (file := _inspect(root, path))]
    return Repo(root, listed is not None, tuple(files), problem)


def _git_files(root: Path, is_root: bool) -> tuple[list[str] | None, str | None]:
    """Tracked files under root, or None and git's reason when it refused a repository."""
    try:
        result = subprocess.run(
            ["git", "ls-files", "-z"],  # noqa: S607  # git from PATH, by design
            cwd=root,
            capture_output=True,
            check=False,
        )
    except OSError:
        return None, "git is not installed" if is_root else None
    if result.returncode:
        lines = result.stderr.decode("utf-8", errors="replace").strip().splitlines()
        reason = (lines[0] if lines else "git failed").removeprefix("fatal: ")
        return None, None if reason.startswith("not a git repository") else reason
    # A name that isn't UTF-8 can't be matched to a file on disk, so it is skipped later.
    return sorted(result.stdout.decode("utf-8", errors="replace").split("\0")[:-1]), None


def _all_files(root: Path) -> list[str]:
    """Every file under root, without descending into folders that never count."""
    found = []
    for folder, subfolders, names in os.walk(root):
        subfolders[:] = [n for n in subfolders if n not in _SKIPPED_DIRS | _BUILD_DIRS]
        base = Path(folder).relative_to(root)
        found += [(base / name).as_posix() for name in names]
    return sorted(found)


def _inspect(root: Path, path: str) -> SourceFile | None:
    """Describe one file, or return None if it doesn't count."""
    pure = PurePosixPath(path)
    skipped = (
        _SKIPPED_DIRS.intersection(pure.parts[:-1])
        or pure.name == ".git"  # git's own metadata, a file in worktrees
        or _GENERATED_NAME.search(pure.name)
    )
    full = root / path
    info = None if skipped else _stat(full)
    if info is None or not stat.S_ISREG(info.st_mode) or info.st_size > MAX_FILE_BYTES:
        return None
    try:
        data = full.read_bytes()
    except OSError:  # unreadable, such as a file only its owner may open
        return None
    if b"\0" in data[:8000]:
        return None
    text = data.decode("utf-8", errors="replace")
    language = LANGUAGES.get(pure.suffix.lower())
    lines = text.splitlines()
    if language and (
        _GENERATED_MARKER.search("\n".join(lines[:5])) or len(text) > MINIFIED_LINE * len(lines)
    ):
        return None
    return SourceFile(path, language, len(lines), bool(_TEST_PATH.search(path)))


def _stat(path: Path) -> os.stat_result | None:
    """The file's details, or None when it is gone (tracked but deleted) or unreadable."""
    try:
        return path.stat()
    except OSError:
        return None
