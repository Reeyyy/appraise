# AGENTS.md

Guidance for AI coding agents working in this repository. Humans should start with the [README](README.md).

## Project

Appraise scores a codebase from 0 to 100 on six dimensions. The design, including the rubric, the architecture and the reasoning behind both, is in [docs/design.md](docs/design.md). Read it before changing behaviour.

**Status:** design phase. No code exists yet. Work is tracked in GitHub Issues under the [v0.1 milestone](https://github.com/Reeyyy/appraise/milestone/1); start with the project setup issue (#1).

## Commands

None yet. Issue #1 sets up the toolchain (uv, ruff, mypy, pytest) and must replace this section with the real commands.

## Principles

- **Simple and readable over clever.** This tool judges code quality, so its own code must score highly on its own scan.
- **Deterministic wherever possible.** Measurement and scoring are pure and repeatable. AI judgement is used only where measurement cannot see, and every judgement must cite a file and line.
- **The scoring package does no I/O.** It takes measurements and judgements in and returns scores. This keeps it fully testable and lets quick wins rescore cheaply.
- **Never print secret values.** Report the file, line and kind of secret only.
- **Call proven tools instead of reimplementing them** (gitleaks, osv-scanner, tree-sitter).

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
