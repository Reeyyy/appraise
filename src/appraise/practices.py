"""Measured checks on how a repository is set up: tests, CI, docs, lockfiles and file sizes."""

import re
from pathlib import PurePosixPath

from appraise.inventory import Repo
from appraise.model import Assessment, Finding
from appraise.rubric import Rubric

TARGET_TEST_RATIO = 0.5
"""Test code half the size of the code it tests earns full credit."""

LARGE_FILE_LINES = 1000
"""Above this an agent can't read a file in one go."""

CI_PATHS = re.compile(
    r"^(\.github/workflows/[^/]+\.ya?ml|\.gitlab-ci\.yml|\.circleci/config\.yml|azure-pipelines\.yml"
    r"|Jenkinsfile|bitbucket-pipelines\.yml|\.buildkite/[^/]+\.ya?ml|\.travis\.yml)$"
)
AGENT_FILES = (
    "AGENTS.md",
    "CLAUDE.md",
    "GEMINI.md",
    ".cursorrules",
    ".github/copilot-instructions.md",
)

_ENTRIES = r"\n(?:[ \t]*(?:#.*|python\s*=.*)?\n)*[ \t]*(?!python\s*=)\w"
"""A TOML table's first entry, past blank lines, comments and Poetry's python entry."""

# Manifest name: (lockfile names, pattern that shows it declares dependencies).
LOCKFILES = {
    "package.json": (
        ("package-lock.json", "yarn.lock", "pnpm-lock.yaml", "bun.lock", "bun.lockb"),
        re.compile(r'"(dev)?[dD]ependencies"\s*:\s*\{\s*"'),
    ),
    "pyproject.toml": (
        ("uv.lock", "poetry.lock", "pdm.lock"),
        re.compile(
            r"^dependencies\s*=\s*\[\s*['\"]|^\[tool\.poetry\.dependencies\]" + _ENTRIES, re.M
        ),
    ),
    "Pipfile": (("Pipfile.lock",), re.compile(r"^\[packages\]" + _ENTRIES, re.M)),
    "Cargo.toml": (("Cargo.lock",), re.compile(r"^\[dependencies\]" + _ENTRIES, re.M)),
    "go.mod": (("go.sum",), re.compile(r"^require\b", re.M)),
    "Gemfile": (("Gemfile.lock",), re.compile(r"^gem ", re.M)),
    "composer.json": (("composer.lock",), re.compile(r'"require"\s*:\s*\{\s*"')),
}
_ACTION = re.compile(r"^\s*(?:-\s*)?uses:\s*['\"]?([^'\"\s#]+)", re.M)
_PINNED = re.compile(r"@[0-9a-f]{40}$")


def check_practices(repo: Repo, rubric: Rubric) -> tuple[Assessment, ...]:
    """Every practice check that has something to look at."""
    checks = (test_ratio, automated_testing, documentation, context_size, supply_chain)
    return tuple(assessment for check in checks if (assessment := check(repo, rubric)))


def test_ratio(repo: Repo, rubric: Rubric) -> Assessment | None:
    """How much test code there is, against the code it tests."""
    source = sum(file.lines for file in repo.code if not file.is_test)
    tests = sum(file.lines for file in repo.code if file.is_test)
    if not source:
        return None
    criterion = "reliability.test_ratio"
    if not tests:
        finding = rubric.penalties["no_tests"].finding(criterion, "No tests found", effort="large")
        return Assessment(criterion, "measured", "No tests found", (finding,))
    ratio = tests / source
    summary = f"Test code is {ratio:.0%} the size of the source code"
    if ratio >= TARGET_TEST_RATIO:
        return Assessment(criterion, "measured", summary)
    penalty = 100 * (1 - ratio / TARGET_TEST_RATIO)
    message = (
        f"Test code is {ratio:.0%} the size of the source code; aim for {TARGET_TEST_RATIO:.0%}"
    )
    finding = Finding(criterion, message, penalty, "medium")
    return Assessment(criterion, "measured", summary, (finding,))


def automated_testing(repo: Repo, rubric: Rubric) -> Assessment | None:
    """Whether tests run automatically, not only when someone remembers."""
    if not any(file.is_test for file in repo.code):
        return None
    criterion = "reliability.automated_testing"
    ci = sorted(path for path in repo.paths if CI_PATHS.match(path))
    if ci:
        return Assessment(criterion, "measured", f"CI configured in {ci[0]}")
    finding = rubric.penalties["no_ci"].finding(
        criterion, "No CI configuration found; tests only run by hand", effort="small"
    )
    return Assessment(criterion, "measured", "No CI found", (finding,))


def documentation(repo: Repo, rubric: Rubric) -> Assessment:
    """A README for people, an instructions file for agents, and docs beyond the README."""
    criterion = "ai_readiness.documentation"
    root_names = {PurePosixPath(path).stem.upper() for path in repo.paths if "/" not in path}
    parts = {
        "README": ("README" in root_names, "no_readme", "No README"),
        "agent file": (
            any(path in repo.paths for path in AGENT_FILES),
            "no_agent_file",
            "No agent instructions file, such as AGENTS.md",
        ),
        "docs": (
            any(path.startswith(("docs/", "doc/")) for path in repo.paths),
            "no_docs_folder",
            "No docs folder",
        ),
    }
    findings = tuple(
        rubric.penalties[penalty].finding(criterion, message, effort="small")
        for present, penalty, message in parts.values()
        if not present
    )
    found = [name for name, (present, _, _) in parts.items() if present]
    summary = f"Found {', '.join(found)}" if found else "No documentation found"
    return Assessment(criterion, "measured", summary, findings)


def context_size(repo: Repo, rubric: Rubric) -> Assessment | None:
    """Whether code files are small enough for an agent to read whole."""
    if not repo.code:
        return None
    criterion = "ai_readiness.context_size"
    large = [file for file in repo.code if file.lines > LARGE_FILE_LINES]
    findings = tuple(
        rubric.penalties["large_file"].finding(
            criterion, f"{file.lines:,} lines, more than an agent reads at once", file=file.path
        )
        for file in large
    )
    summary = f"{len(large)} of {len(repo.code)} code files over {LARGE_FILE_LINES:,} lines"
    return Assessment(criterion, "measured", summary, findings)


def supply_chain(repo: Repo, rubric: Rubric) -> Assessment | None:
    """Locked dependency versions and CI actions pinned to a commit."""
    criterion = "security.supply_chain"
    findings = []
    checked = 0
    for name, (lockfiles, declares) in LOCKFILES.items():
        for manifest in repo.named(name):
            if not declares.search(repo.read(manifest)):
                continue
            checked += 1
            if not _has_lockfile(repo, manifest, lockfiles):
                message = f"Dependencies are not locked; commit one of {', '.join(lockfiles)}"
                findings.append(
                    rubric.penalties["unlocked_dependencies"].finding(
                        criterion, message, file=manifest, effort="small"
                    )
                )
    for workflow in sorted(path for path in repo.paths if path.startswith(".github/workflows/")):
        text = repo.read(workflow)
        for match in _ACTION.finditer(text):
            action = match.group(1)
            if action.startswith(("./", "docker://")):
                continue
            checked += 1
            if not _PINNED.search(action):
                line = text.count("\n", 0, match.start(1)) + 1
                message = f"{action} is not pinned to a commit"
                findings.append(
                    rubric.penalties["unpinned_action"].finding(
                        criterion, message, file=workflow, line=line, effort="small"
                    )
                )
    if not checked:
        return None
    summary = f"{len(findings)} of {checked} dependency sources unlocked or unpinned"
    return Assessment(criterion, "measured", summary, tuple(findings))


def _has_lockfile(repo: Repo, manifest: str, lockfiles: tuple[str, ...]) -> bool:
    """A lockfile beside the manifest or in any folder above it, as workspaces do."""
    folder = PurePosixPath(manifest).parent
    for parent in (folder, *folder.parents):
        if any((parent / lockfile).as_posix() in repo.paths for lockfile in lockfiles):
            return True
    return False
