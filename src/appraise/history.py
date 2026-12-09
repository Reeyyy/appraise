"""What git history says about a repository: its age, its people and where it changes."""

import subprocess
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

YEAR_SECONDS = 365 * 24 * 60 * 60
DAY_SECONDS = 24 * 60 * 60

COMMITS = ("git", "log", "--format=%H %at %aE %aN", "--", ".")
"""Each commit's hash, time and author's email and name, after .mailmap. Cheap even on long
histories."""
CHANGES = (
    "git", "-c", "core.quotePath=false", "log", "--format=", "--name-only", "--no-renames",
    "--relative",
)  # fmt: skip
"""The paths each commit changed under the folder, unquoted. Run only over the last year."""


@dataclass(frozen=True)
class History:
    head: str
    first_commit: int
    """Unix time of the first commit."""
    last_commit: int
    contributors: int
    shallow: bool
    """Whether this is a shallow clone, which holds only the latest commits."""
    changes: Mapping[str, int]
    """How many commits touched each file in the year before the last commit."""

    def age_years(self, now: int) -> float:
        return round((now - self.first_commit) / YEAR_SECONDS, 1)

    def days_since_last_commit(self, now: int) -> int:
        return max(0, (now - self.last_commit) // DAY_SECONDS)


def load_history(root: Path) -> History | None:
    """Read the history of the current branch, or None if there isn't one.

    In a subfolder of a repository, only commits and paths under it count.
    """
    commits = [line.split(" ", 3) for line in (_git(root, *COMMITS) or "").splitlines()]
    if not commits:
        return None
    times = [int(time) for _, time, *_ in commits]
    year_start = datetime.fromtimestamp(times[0] - YEAR_SECONDS, UTC).isoformat()
    changed = _git(root, *CHANGES, f"--since={year_start}") or ""
    return History(
        head=commits[0][0],
        first_commit=min(times),
        last_commit=times[0],
        contributors=_people([(email, name) for _, _, email, name in commits]),
        shallow=_git(root, "git", "rev-parse", "--is-shallow-repository") == "true\n",
        changes=Counter(path for path in changed.splitlines() if path),
    )


def _people(authors: list[tuple[str, str]]) -> int:
    """How many people wrote these commits.

    Authors who share an email or a name are one person, as when someone commits from both a work
    and a personal address.
    """
    parent: dict[str, str] = {}

    def person(identity: str) -> str:
        while parent.setdefault(identity, identity) != identity:
            identity = parent[identity]
        return identity

    for email, name in authors:
        identities = [f"<{email.lower()}>" if email else "", name.strip().casefold()]
        found = [person(identity) for identity in identities if identity]
        for other in found[1:]:
            parent[other] = found[0]
    return len({person(identity) for identity in parent})


def _git(root: Path, *args: str) -> str | None:
    """A git command's output, or None if it failed."""
    result = subprocess.run(  # noqa: S603  # fixed git commands
        args, cwd=root, capture_output=True, check=False, encoding="utf-8", errors="replace"
    )
    return None if result.returncode else result.stdout
