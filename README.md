# Appraise

[![check](https://github.com/Reeyyy/appraise/actions/workflows/check.yml/badge.svg)](https://github.com/Reeyyy/appraise/actions/workflows/check.yml)

AI now writes most of our code, faster than anyone can read it. Appraise gives any codebase a quick appraisal: a score out of 100 on six measures of its health, and the quick fixes that would raise it most.

Appraise scores a codebase from 0 to 100 on six things: security, maintainability, reliability, fit for purpose, modernity and AI readiness. Every point it takes off comes from a specific finding, with the file and line wherever there is one.

![Appraise scoring its own code: progress lines for each dimension, then 100 in all six](docs/appraise.svg)

That's Appraise on its own code, with an agent's answers to its questions. On a repository with no answers yet, Fit for purpose shows as not assessed.

Appraise is in early development and hasn't had a release yet.

## Install

You need [uv](https://docs.astral.sh/uv/).

```sh
uv tool install git+https://github.com/Reeyyy/appraise
```

The first scan downloads the scanners Appraise runs, gitleaks, osv-scanner and opengrep, into `~/.cache/appraise`: about 230 MB, once. Each is pinned to one release and checked against its SHA-256 digest before it runs. Offline, Appraise uses copies on your PATH, or skips their checks and says why.

## Usage

```sh
appraise                         # score the current folder
appraise ../api                  # score another folder
appraise ../api ../web           # compare repositories in one table
appraise all                     # every repository in this folder and its subfolders
appraise details security        # each check in one dimension, with file:line
appraise quick-wins              # fixes ranked by points gained for the effort
appraise quick-wins --limit 20   # more of them than the default 10
appraise --json                  # the full report as JSON
appraise --fail-under 70         # exit with 1 if any score is below 70
appraise --run-tests             # also run the repository's tests, to time them
```

At a terminal, a line per dimension fills in as each check finishes, the way pytest shows a test run: `.` for a check that was assessed, `s` for one that was skipped.

Scores of 80 and above are green, 60 to 79 yellow, 40 to 59 amber and below 40 red.

## On well-known repositories

Four popular projects, scored side by side with `appraise express requests flask juice-shop`, after Claude Code answered each one's questions:

![Appraise comparing Express, Requests, Flask and OWASP Juice Shop: overall 89, 87, 80 and 72](docs/examples.svg)

- **[Express](https://github.com/expressjs/express)** (89) is clean, well tested and does exactly what its README says. It loses points on AI readiness: plain JavaScript with no types, and no instructions file for agents.
- **[Requests](https://github.com/psf/requests)** (87) is solid throughout. Security drops to 70 for key-like strings in code it vendored years ago, still in its history, and a few of its dependencies are pinned several major versions behind.
- **[Flask](https://github.com/pallets/flask)** (80) is well built and fully fit for purpose, but its lockfile pins versions of its development tools with known critical vulnerabilities, which holds Security at 40 until they're upgraded.
- **[OWASP Juice Shop](https://github.com/juice-shop/juice-shop)** (72) is insecure on purpose, for security training. It tests well and does what it promises, yet Security falls to 15: SQL injection, secrets in the code, 54 vulnerable packages, and routes such as editing any product that anyone can call.

Scanned on 9 December 2026, at Express 43fca52, Requests 76dfda3, Flask 49943b5 and Juice Shop 9fdb1f8.

## What it checks

| Dimension | Question | Checks |
|---|---|---|
| Security | Can it be attacked? | Committed secrets, vulnerable dependencies, unsafe code, access control, injection, configuration, supply chain |
| Maintainability | Can it keep being worked on? | Complexity, function length, duplication, dead code, coupling, change hotspots |
| Reliability | Will it break? | Tests, test quality, error handling, CI |
| Fit for purpose | Does it do what it says, and only that? | Features the README claims, whether they're tested, features nobody asked for, setup instructions |
| Modernity | How dated is it? | Runtime end of life, dependency age, deprecated APIs |
| AI readiness | How well can agents work in it? | Type coverage, docs and agent instructions, consistent conventions, file sizes, test speed |

Appraise measures what it can itself:

- [lizard](https://github.com/terryyin/lizard) for complexity and git history for hotspots
- [gitleaks](https://github.com/gitleaks/gitleaks) for secrets, and [osv-scanner](https://github.com/google/osv-scanner) for vulnerable dependencies
- [opengrep](https://github.com/opengrep/opengrep) with its [community rules](https://github.com/opengrep/opengrep-rules) for unsafe code, injection and unsafe settings
- [endoflife.date](https://endoflife.date) for runtime support, and [deps.dev](https://deps.dev) for how far dependencies lag their latest release
- Python's own parser, and patterns for JavaScript, TypeScript and Go, for import cycles, unused code, swallowed errors, tests without assertions and type hints

Your code never leaves your machine. Appraise sends endoflife.date the runtime's name, such as `python`, and deps.dev your direct dependencies' names. osv-scanner looks up their names and versions at [osv.dev](https://osv.dev).

`--run-tests` runs the repository's own test suites the way its developers do, `pytest`, `npm test`, `go test` or `cargo test`, to time them. It runs the repository's code, so it only happens when you ask.

## How scores work

Each check starts at 100 and loses points for every finding. A dimension is the weighted average of its checks, and the overall score is the weighted average of the dimensions. The weights depend on what the repository is: a library, a web service, a command-line tool and so on.

A few findings are serious enough to cap a dimension however well the rest does. A secret in the code caps Security at 30, and having no tests caps Reliability at 30.

Most checks are measured. A few need an agent's judgement (see below). A check that didn't run is left out rather than scored as zero, and the report says how much of each dimension was assessed. That way a high score from little evidence doesn't pass for a high score from a full scan.

The scoring is plain arithmetic over the findings. That makes quick wins exact: Appraise removes a finding, scores again and reports the difference.

All weights, caps and bands live in one file, [rubric.toml](src/appraise/rubric.toml). [docs/design.md](docs/design.md) explains the reasoning.

## With an agent

Some questions need judgement. Does the README promise features that don't exist? Does every private route check who's asking? Appraise doesn't call a model for these. It asks the coding agent you already use, and only about what it couldn't measure.

```sh
appraise install-skill
```

This installs an [Agent Skill](https://agentskills.io) for Claude Code, VS Code with Copilot, Codex, Cursor and OpenCode. Ask your agent to appraise a repository and it answers Appraise's questions, citing a file and line for every finding. Appraise checks that each citation exists and throws out any that don't. Answers are saved against the commit, so the next scan reuses them until the code changes.

## Development

```sh
uv sync
uv run scripts/check.py
```

The check script runs ruff, strict mypy, the tests with 100% branch coverage, the tests again on Python 3.12, and finally Appraise on itself, which has to score at least 85 in every dimension. [AGENTS.md](AGENTS.md) covers the layout and conventions.

## Licence

[MIT](LICENSE)
