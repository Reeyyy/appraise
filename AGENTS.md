# AGENTS.md

Guidance for AI coding agents working in this repository. Humans should start with the [README](README.md).

## Project

Appraise scores a codebase from 0 to 100 on six dimensions. The design, including the rubric, the architecture and the reasoning behind both, is in [docs/design.md](docs/design.md). Read it before changing behaviour.

**Status:** early development, working towards the first release. Work is tracked in GitHub Issues under the [v0.1 milestone](https://github.com/Reeyyy/appraise/milestone/1).

## Layout

The package in `src/appraise/` follows the pipeline measure → judge → score → report:

- **Measure:** `inventory.py` (which files count), `profile.py` (language, framework, profile), `history.py` (git), `practices.py` (tests, CI, docs, lockfiles), `metrics.py` (complexity, length, duplication, hotspots), `scanners.py` (gitleaks, osv-scanner), `code_scan.py` (opengrep), `modernity.py` (endoflife.date), `freshness.py` (deps.dev), `structure.py` (import cycles, dead code), `habits.py` (swallowed errors, tests without assertions), `type_coverage.py`, `conventions.py` (linters and their enforcement), `test_run.py` (`--run-tests`). `parsing.py` reads the code once for the checks that look inside it, and `tools.py` downloads the pinned scanners in `tools.toml`. `scan.py` registers every check with the criteria it assesses and runs them side by side.
- **Judge:** `judge.py` holds the questions for the agent and validates its answers.
- **Score:** `scoring.py`, pure functions over `model.py`'s findings. `rubric.toml` says what is scored and how much it counts; `rubric.py` loads and validates it. Changing a weight, band or cap means bumping its `version`.
- **Report:** `report.py` builds the JSON report, the one contract every output reads, defined by `report.schema.json`. `terminal.py` renders it for people; `--json` prints it for agents and scripts. `cli.py` is the `appraise` command.
- `skill/SKILL.md`: the Agent Skill, installed by `appraise install-skill`.
- `tests/`: pytest tests.
- `scripts/check.py`: runs every check.
- `docs/design.md`: the design.

The package is published as `repoappraise` (the bare name is taken on PyPI); the import name and command are `appraise`.

## Commands

Requires [uv](https://docs.astral.sh/uv/). Run from the repository root.

```sh
uv sync                    # install dependencies into .venv
uv run appraise --help     # run the CLI
uv run scripts/check.py    # every check; must pass before a pull request
```

`scripts/check.py` runs, in order, stopping at the first failure:

```sh
uv run ruff check                                   # lint
uv run ruff format --check                          # formatting
uv run mypy                                         # type check, strict
uv run pytest --cov                                 # tests; 100% branch coverage required
uv run --isolated --python 3.12 pytest --quiet      # tests on the oldest supported Python
uv run appraise --fail-under 85                     # Appraise scores itself
```

Run `uv run ruff format` to fix formatting. CI runs the same script on Linux, Windows and macOS for every pull request ([.github/workflows/check.yml](.github/workflows/check.yml)); keep its actions pinned to a commit.

## Principles

- **Simple and readable over clever.** This tool judges code quality, so its own code must score highly on its own scan.
- **Deterministic wherever possible.** Measurement and scoring are pure and repeatable. AI judgement is used only where measurement cannot see, and every judgement must cite a file and line.
- **The scoring package does no I/O.** It takes measurements and judgements in and returns scores. This keeps it fully testable and lets quick wins rescore cheaply.
- **Never print secret values.** Report the file, line and kind of secret only.
- **Call proven tools instead of reimplementing them** (gitleaks, osv-scanner, opengrep, lizard). Pin each in `tools.toml` with the SHA-256 digest of every download.
- **A measured criterion must be precise.** It replaces the agent's judgement, so count only what a check can tell for certain, and check new checks by hand on real repositories for false positives.

## Conventions

- Python, typed throughout, checked with mypy in strict mode.
- Every behaviour change comes with a test.
- Keep functions small and files focused. If a file needs a table of contents, split it.
- Comments explain why, not what.
- Write plain hyphens, not em dashes, in code, comments and docs.

## Licensing

Appraise is MIT. Code may be copied only from MIT or Apache-2.0 projects, and each copy must be recorded in [NOTICE](NOTICE) with its source, licence and copyright. Never copy code from AGPL, GPL or non-standard licences; the policy table is in [docs/design.md](docs/design.md#licensing).

## Changes

- Work on a branch and open a pull request; do not push to `main`.
- Link the issue the change closes.
- Do not edit `CHANGELOG.md` by hand once it exists; release tooling generates it.
- When a change alters the design, update [docs/design.md](docs/design.md) in the same pull request.
