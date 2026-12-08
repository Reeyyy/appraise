"""Command-line interface."""

import argparse
from collections.abc import Sequence
from importlib.metadata import version

DISTRIBUTION = "repoappraise"
DESCRIPTION = "Score a codebase from 0 to 100 on six dimensions."


def build_parser() -> argparse.ArgumentParser:
    """Build the argument parser for the ``appraise`` command."""
    parser = argparse.ArgumentParser(prog="appraise", description=DESCRIPTION)
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {version(DISTRIBUTION)}",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the command line and return the process exit code."""
    parser = build_parser()
    parser.parse_args(argv)
    parser.print_help()
    return 0
