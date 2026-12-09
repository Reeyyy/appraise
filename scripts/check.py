"""Run every check that must pass before a pull request.

Usage: uv run scripts/check.py

Stops at the first failing check and exits non-zero.
"""

import shutil
import subprocess
import sys

OLDEST_SUPPORTED_PYTHON = "3.12"
SELF_SCAN_MINIMUM = "85"
"""Appraise must score at least this on itself, overall and in every dimension."""


def checks(uv: str) -> list[list[str]]:
    """Return each check as a command line, in the order they run."""
    return [
        [uv, "run", "ruff", "check"],
        [uv, "run", "ruff", "format", "--check"],
        [uv, "run", "mypy"],
        [uv, "run", "pytest", "--cov"],
        [uv, "run", "--isolated", "--python", OLDEST_SUPPORTED_PYTHON, "pytest", "--quiet"],
        [uv, "run", "appraise", "--fail-under", SELF_SCAN_MINIMUM],
    ]


def main() -> int:
    """Run the checks and return the process exit code."""
    uv = shutil.which("uv")
    if uv is None:
        print("uv not found. Install it: https://docs.astral.sh/uv/", file=sys.stderr)
        return 1

    for command in checks(uv):
        print(f"\n$ uv {' '.join(command[1:])}", flush=True)
        result = subprocess.run(command, check=False)  # noqa: S603  # fixed commands, no outside input
        if result.returncode != 0:
            print("\nCheck failed.", file=sys.stderr)
            return 1

    print("\nAll checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
