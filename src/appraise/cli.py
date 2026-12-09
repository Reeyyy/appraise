"""Command-line interface. ``appraise`` on its own scans the current folder."""

import argparse
import io
import json
import os
import shutil
import sys
import time
from collections.abc import Callable, Sequence
from importlib.metadata import version
from importlib.resources import files
from pathlib import Path

from appraise import judge, terminal
from appraise.report import QUICK_WINS, build_report
from appraise.rubric import Rubric, load_rubric
from appraise.scan import Progress, open_repo, scan
from appraise.scoring import score
from appraise.terminal import Report

DISTRIBUTION = "repoappraise"
DESCRIPTION = "Score a codebase from 0 to 100 on six dimensions."
COMMANDS = ("scan", "all", "details", "quick-wins", "questions", "install-skill")
SKILL_FOLDERS = (Path(".claude", "skills"), Path(".agents", "skills"))
"""Claude Code reads the first; VS Code, Codex, Cursor and OpenCode read the second."""
SEARCH_DEPTH = 3
"""How many folders deep ``appraise all`` looks for repositories."""
HERE = "the folder to score (default: the current folder)"
NARROWEST = 60
"""Rules never get narrower than this, however narrow the terminal says it is."""

type Handler = Callable[[argparse.Namespace, Rubric, terminal.Style], int]


def build_parser(rubric: Rubric) -> argparse.ArgumentParser:
    """Build the argument parser for the ``appraise`` command."""
    parser = argparse.ArgumentParser(
        prog="appraise",
        description=DESCRIPTION,
        epilog="With no command, appraise scans: `appraise` scores the current folder. "
        "See `appraise scan --help` for its options.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {version(DISTRIBUTION)}")
    parser.set_defaults(profile=None, limit=QUICK_WINS, run_tests=False)
    commands = parser.add_subparsers(dest="command", metavar="COMMAND")

    def command(name: str, summary: str, *, scans: bool = True) -> argparse.ArgumentParser:
        sub = commands.add_parser(name, help=summary, description=f"{summary.capitalize()}.")
        sub.add_argument(
            "--profile", choices=list(rubric.profiles), help="override the detected profile"
        )
        if scans:
            sub.add_argument(
                "--run-tests",
                action="store_true",
                help="run the repository's own tests to time them (runs its code)",
            )
        return sub

    scan_command = command("scan", "score one or more repositories (the default command)")
    scan_command.add_argument(
        "paths", nargs="*", type=_folder, default=[Path()], metavar="PATH", help=HERE
    )
    scan_command.add_argument("--json", action="store_true", help="print the full report as JSON")
    scan_command.add_argument(
        "--fail-under",
        type=int,
        metavar="N",
        help="exit with status 1 if the overall score or any assessed dimension is below N",
    )
    every = commands.add_parser(
        "all",
        help="score every repository in a folder, side by side",
        description="Score every git repository in a folder and its subfolders, side by side.",
    )
    every.add_argument("path", nargs="?", type=_folder, default=Path(), metavar="PATH", help=HERE)
    every.add_argument(
        "--run-tests", action="store_true", help="run each repository's own tests to time them"
    )
    details = command("details", "show every criterion and finding in one dimension")
    details.add_argument("dimension", help="a dimension, such as security or ai-readiness")
    details.add_argument("path", nargs="?", type=_folder, default=Path(), metavar="PATH", help=HERE)
    wins = command("quick-wins", "list the fixes that raise the score most for the effort")
    wins.add_argument("path", nargs="?", type=_folder, default=Path(), metavar="PATH", help=HERE)
    wins.add_argument(
        "--limit", type=_positive, default=10, metavar="N", help="how many to list (default 10)"
    )
    questions = command("questions", "print the questions for an agent to answer", scans=False)
    questions.add_argument(
        "path", nargs="?", type=_folder, default=Path(), metavar="PATH", help=HERE
    )
    skill = "install the Appraise skill for Claude Code, VS Code, Codex, Cursor and OpenCode"
    commands.add_parser("install-skill", help=skill, description=f"{skill.capitalize()}.")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the command line and return the process exit code."""
    started = time.perf_counter()
    arguments = list(sys.argv[1:] if argv is None else argv)
    if not arguments or arguments[0] not in (*COMMANDS, "-h", "--help", "--version"):
        arguments.insert(0, "scan")
    rubric = load_rubric()
    parser = build_parser(rubric)
    args = parser.parse_args(arguments)
    args.started = started
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(encoding="utf-8")  # bars and arrows on every console
    # One short of the edge, as pytest does: a line that fills it wraps into the next on Windows.
    width = max(NARROWEST, shutil.get_terminal_size().columns - 1)
    style = terminal.Style(sys.stdout.isatty() and not os.environ.get("NO_COLOR"), width)
    handlers: dict[str, Handler] = {
        "scan": _scan,
        "all": _all,
        "details": _details,
        "quick-wins": _quick_wins,
        "questions": _questions,
        "install-skill": _install_skill,
    }
    return handlers[args.command](args, rubric, style)


def _scan(args: argparse.Namespace, rubric: Rubric, style: terminal.Style) -> int:
    if args.json:
        reports = [_report(path, rubric, args) for path in args.paths]
        print(json.dumps(reports[0] if len(reports) == 1 else reports, indent=2))
    elif len(args.paths) == 1:
        progress = _progress(rubric, style)
        reports = [_report(args.paths[0], rubric, args, progress)]
        print(terminal.overview(reports[0], _elapsed(args), style, opened=bool(progress)))
    else:
        reports = _table(args, args.paths, rubric, style)
    return _below(args.fail_under, reports)


def _table(
    args: argparse.Namespace, paths: Sequence[Path], rubric: Rubric, style: terminal.Style
) -> list[Report]:
    """Score several repositories and print them side by side, with progress if it's wanted."""
    progress = None
    if _interactive():
        names = [path.resolve().name for path in paths]
        progress = terminal.TableProgress(names, rubric, style, _write)
    reports = [_report(path, rubric, args, progress) for path in paths]
    print(terminal.table(reports, _elapsed(args), style, opened=bool(progress)))
    return reports


def _below(floor: int | None, reports: Sequence[Report]) -> int:
    """Exit status 1 if any overall or assessed dimension score is below the floor."""
    if floor is None:
        return 0
    lowest = min(
        value
        for report in reports
        for value in (report["overall"]["score"], *(d["score"] for d in report["dimensions"]))
        if value is not None
    )
    if lowest < floor:
        print(f"appraise: a score of {lowest} is below {floor}", file=sys.stderr)
        return 1
    return 0


def _all(args: argparse.Namespace, rubric: Rubric, style: terminal.Style) -> int:
    nested = sorted(_repositories(args.path, SEARCH_DEPTH), key=lambda repo: repo.name.lower())
    repos = [args.path, *nested] if (args.path / ".git").exists() else nested
    if not repos:
        print(f"appraise: no git repositories in {args.path.resolve()}", file=sys.stderr)
        return 2
    _table(args, repos, rubric, style)
    return 0


def _repositories(folder: Path, depth: int) -> list[Path]:
    """Repositories in a folder's subfolders, not looking inside repositories or hidden folders.

    Folders that can't be opened, such as system folders in a home folder, are skipped.
    """
    try:
        children = sorted(folder.iterdir())
    except OSError:
        return []
    repos = []
    for child in children:
        if child.name.startswith(".") or not child.is_dir():
            continue
        if (child / ".git").exists():
            repos.append(child)
        elif depth > 1:
            repos += _repositories(child, depth - 1)
    return repos


def _details(args: argparse.Namespace, rubric: Rubric, style: terminal.Style) -> int:
    wanted = args.dimension.lower().replace("-", "_").replace(" ", "_")
    matches = [d for d in rubric.dimensions if d.id.startswith(wanted)]
    if len(matches) != 1:
        names = ", ".join(d.id.replace("_", "-") for d in matches or rubric.dimensions)
        print(f"appraise: choose one dimension: {names}", file=sys.stderr)
        return 2
    progress = _progress(rubric, style)
    report = _report(args.path, rubric, args, progress)
    print(terminal.details(report, matches[0].id, _elapsed(args), style, opened=bool(progress)))
    return 0


def _quick_wins(args: argparse.Namespace, rubric: Rubric, style: terminal.Style) -> int:
    progress = _progress(rubric, style)
    report = _report(args.path, rubric, args, progress)
    print(terminal.quick_wins(report, _elapsed(args), style, opened=bool(progress)))
    return 0


def _questions(args: argparse.Namespace, rubric: Rubric, _style: terminal.Style) -> int:
    repo, _ = open_repo(args.path)
    try:
        judge.prepare(repo)
    except ValueError as error:
        print(f"appraise: {error}", file=sys.stderr)
        return 2
    evidence = scan(args.path, rubric, args.profile)  # only what isn't measured is asked
    measured = {a.criterion for a in evidence.assessments if a.source == "measured"}
    summary = evidence.summary
    print(judge.render_questions(repo, rubric, summary.profile, summary.commit, measured))
    return 0


def _install_skill(_args: argparse.Namespace, _rubric: Rubric, _style: terminal.Style) -> int:
    skill = files("appraise").joinpath("skill", "SKILL.md").read_text(encoding="utf-8")
    for folder in SKILL_FOLDERS:
        target = Path.home() / folder / "appraise" / "SKILL.md"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(skill, encoding="utf-8")
        print(f"Installed {target}")
    print("Ask your agent to appraise a repository, or run: appraise")
    return 0


def _report(
    path: Path, rubric: Rubric, args: argparse.Namespace, progress: Progress | None = None
) -> Report:
    """Scan and score a repository, as the JSON report every output renders."""
    evidence = scan(path, rubric, args.profile, progress, run_tests=args.run_tests)
    scores = score(rubric, evidence.summary.profile, evidence.assessments, evidence.not_assessed)
    return build_report(evidence, scores, rubric, args.limit)


def _progress(rubric: Rubric, style: terminal.Style) -> terminal.ScanProgress | None:
    """Progress lines for one repository, shown only to a person at a terminal."""
    return terminal.ScanProgress(rubric, style, _write) if _interactive() else None


def _interactive() -> bool:
    return sys.stdout.isatty()


def _write(text: str) -> None:
    sys.stdout.write(text)
    sys.stdout.flush()


def _elapsed(args: argparse.Namespace) -> float:
    """Seconds since the command started, for the closing rule."""
    return float(time.perf_counter() - args.started)


def _positive(text: str) -> int:
    """A command-line count, which must be a whole number of at least 1."""
    if not text.isdigit() or int(text) < 1:
        message = f"not a whole number of at least 1: {text}"
        raise argparse.ArgumentTypeError(message)
    return int(text)


def _folder(text: str) -> Path:
    """A command-line path, which must be an existing folder."""
    path = Path(text)
    if not path.is_dir():
        message = f"no such folder: {text}"
        raise argparse.ArgumentTypeError(message)
    return path
