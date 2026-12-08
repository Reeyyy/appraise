# Appraise

Score any codebase from 0 to 100 on six dimensions, so you know where it stands without reading every line.

```
my-repo  ·  Python · FastAPI web service · 42k lines · 3 yrs · 4 contributors · active this week
overall 65  YELLOW  ·  Keep building, watch Security

Security          41  ██████░░░░░░░░░  RED     2 critical
Maintainability   72  ███████████░░░░  YELLOW
Reliability       58  █████████░░░░░░  AMBER
Fit for purpose   81  ████████████░░░  GREEN
Modernity         66  ██████████░░░░░  YELLOW
AI readiness      77  ████████████░░░  YELLOW

Quick wins: 3 fixes take Security 41 → 63  (run: appraise quick-wins)
```

> **Status:** design phase. Nothing runs yet. See [docs/design.md](docs/design.md) for how it will work and the [v0.1 milestone](https://github.com/Reeyyy/appraise/milestone/1) for progress.

## Why

Agentic workflows mean teams ship tens of thousands of lines a month. Nobody reads all of it. Appraise gives each repo a short, repeatable set of numbers: is it secure, can it be maintained, does it do what it claims, how dated is it, and how well can AI agents work in it.

## Usage (planned)

```sh
appraise                        # the six scores
appraise details security       # why a score is what it is, with file:line evidence
appraise quick-wins             # cheapest fixes, ranked by points gained
```

It also ships as an [Agent Skill](https://agentskills.io), so it runs inside Claude Code, OpenCode, VS Code / Copilot, Codex and Cursor, using the agent you already have for the parts that need judgement.

## Licence

[MIT](LICENSE)
