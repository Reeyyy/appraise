# Appraise

[![check](https://github.com/Reeyyy/appraise/actions/workflows/check.yml/badge.svg)](https://github.com/Reeyyy/appraise/actions/workflows/check.yml)

Appraise scores a codebase from 0 to 100 on six things: security, maintainability, reliability, fit for purpose, modernity and AI readiness. Every point it takes off comes from a specific finding, with the file and line wherever there is one, and it tells you which fixes would raise the score most.

![Appraise scoring its own code: overall 99, with three small quick wins](docs/appraise.svg)

That's Appraise on its own code, with both scanners installed and an agent's answers to its questions. On a repository with no answers yet, Fit for purpose shows as not assessed.

Appraise is in early development and hasn't had a release yet.

## Install

You need [uv](https://docs.astral.sh/uv/).

```sh
uv tool install git+https://github.com/Reeyyy/appraise
```

Security checks rely on two scanners. Appraise runs without them but scores less of Security:

```sh
winget install Gitleaks.Gitleaks Google.OSVScanner   # Windows
brew install gitleaks osv-scanner                     # macOS and Linux
```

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
```

Scores of 80 and above are green, 60 to 79 yellow, 40 to 59 amber and below 40 red.

## What it checks

| Dimension | Question | Checks |
|---|---|---|
| Security | Can it be attacked? | Committed secrets, vulnerable dependencies, unsafe code, access control, injection, configuration, supply chain |
| Maintainability | Can it keep being worked on? | Complexity, function length, duplication, dead code, coupling, change hotspots |
| Reliability | Will it break? | Tests, test quality, error handling, CI |
| Fit for purpose | Does it do what it says, and only that? | Features the README claims, whether they're tested, features nobody asked for, setup instructions |
| Modernity | How dated is it? | Runtime end of life, dependency age, deprecated APIs |
| AI readiness | How well can agents work in it? | Type coverage, docs and agent instructions, consistent conventions, file sizes, test speed |

Appraise measures what it can itself. It uses [lizard](https://github.com/terryyin/lizard) for complexity, git history for hotspots, [gitleaks](https://github.com/gitleaks/gitleaks) for secrets, [osv-scanner](https://github.com/google/osv-scanner) for vulnerable dependencies and [endoflife.date](https://endoflife.date) for runtime support. Appraise itself sends nothing but the runtime's name, such as `python`, to endoflife.date. osv-scanner, when installed, looks up your dependencies' names and versions at [osv.dev](https://osv.dev).

## How scores work

Each check starts at 100 and loses points for every finding. A dimension is the weighted average of its checks, and the overall score is the weighted average of the dimensions. The weights depend on what the repository is: a library, a web service, a command-line tool and so on.

A few findings are serious enough to cap a dimension however well the rest does. A secret in the code caps Security at 30, and having no tests caps Reliability at 30.

Most checks are measured. A few need an agent's judgement (see below). A check that didn't run is left out rather than scored as zero, and the report says how much of each dimension was assessed. That way a high score from little evidence doesn't pass for a high score from a full scan.

The scoring is plain arithmetic over the findings. That makes quick wins exact: Appraise removes a finding, scores again and reports the difference.

All weights, caps and bands live in one file, [rubric.toml](src/appraise/rubric.toml). [docs/design.md](docs/design.md) explains the reasoning.

## With an agent

Some questions need judgement. Does the README promise features that don't exist? Are errors swallowed? Appraise doesn't call a model for these. It asks the coding agent you already use.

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
