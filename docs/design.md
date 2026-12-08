# Design

## Problem

Code is now written faster than people can read it. Reviewers skim, ask an AI for a summary, and hope. There is no quick, trustworthy answer to "is this repo any good, and where is it weakest?"

## Goals

- **Numbers first.** Every dimension is a score from 0 to 100. Prose only on request.
- **Repeatable.** The same commit scored twice gives the same numbers, within a small, reported margin.
- **Evidence-backed.** Every point lost traces to a finding with a file and line.
- **Actionable.** Show which fixes raise which score, and by how much.
- **Any language.** Measurement must not depend on a per-language plugin for each metric.
- **Any agent.** Works in Claude Code, OpenCode, VS Code / Copilot, Codex and Cursor, and from a plain terminal.
- **Readable code.** A tool that judges code quality must score highly on its own scan.

## Non-goals

- Fixing code. Appraise reports; the user or their agent fixes.
- Replacing specialist scanners. It calls proven tools rather than reimplementing them.
- A hosted service. It runs locally.

## Output

### Scan

A one-line summary of what the repo is, then six bars, an overall score, a one-line verdict, and a teaser for quick wins. The HTML report adds a hexagon radar chart with one axis per dimension.

The summary line gives the detected profile, main language and framework, size, age, contributor count and recent activity:

```
Python · FastAPI web service · 42k lines · 3 yrs · 4 contributors · active this week
```

### Multiple repos

`appraise <path> <path> ...` scans several repos and shows one row of scores per repo. A combined score across repos comes later, once single-repo accuracy is proven.

### Colour bands

| Band | Range |
|---|---|
| Green | 80 to 100 |
| Yellow | 60 to 79 |
| Amber | 40 to 59 |
| Red | 0 to 39 |

### Details

`appraise details <dimension>` lists each criterion's score and the findings behind it, as short bullets with file:line evidence.

### Quick wins

`appraise quick-wins` ranks open findings by points gained per unit of effort. The gain is exact, not estimated: the scorer is a pure function, so it rescores with each finding resolved and reports the difference.

## Dimensions

Default weights are below; repo profiles adjust them. All weights will be calibrated against real repos before the first release.

| Dimension | Weight | Question | Criteria |
|---|---|---|---|
| Security | 20 | Can it be attacked? | Secrets in code or history, known-vulnerable dependencies, static analysis findings, auth and access control, injection, unsafe configuration, supply chain (pinned CI actions, lockfiles) |
| Maintainability | 20 | Can it keep being worked on? | Complexity, function and file size, duplication, dead code, coupling and dependency cycles, change hotspots (frequently changed and complex) |
| Reliability | 15 | Will it break? | Test presence and coverage, test quality (real assertions, not mocking everything), error handling, CI running tests |
| Fit for purpose | 15 | Does it do what it says? | Claimed features found in code, claimed features covered by tests, documented setup that works |
| Modernity | 15 | How dated is it? | Runtime and framework end-of-life status, dependency age, deprecated APIs and patterns |
| AI readiness | 15 | How well can agents work in it? | Type coverage, documentation and agent instruction files, convention consistency, file sizes that fit in context, test speed |

**No README.** Fit for purpose normally checks the claims in the README and docs. When there are none, the purpose is inferred from the code, the output says so, and confidence drops. The missing docs cost points in AI readiness, not here.

**Language support.** Models work better in widely used languages. This is shown as an information line, for example `Rust: good model support`, and is not scored, so good code in a less common language is not penalised.

### Repo profiles

Not every criterion applies to every repo: a library has no login system, and a script has no deployment. Appraise detects the repo's profile from its manifests and entry points, shows it in the summary line, and accepts `--profile` to override it.

| Profile | Example |
|---|---|
| Library | A package other code imports |
| Web service | An API or backend |
| Web app | A frontend or full-stack application |
| Command-line tool | Something run from a terminal |
| Infrastructure | Terraform, Kubernetes, deployment configuration |
| General | Anything that fits none of the above; uses the default weights |

Each profile sets its own weights and marks criteria that do not apply. A criterion that does not apply is skipped, and its weight is shared among the rest of its dimension, so a repo is never marked down for something it should not have.

### The rubric file

Dimensions, criteria and their weights, profiles, colour bands and critical caps all live in one versioned file, [`src/appraise/rubric.toml`](../src/appraise/rubric.toml). Loading it checks every rule (weights add up to 100, bands cover 0 to 100, every reference exists), so a mistake fails with a message naming the exact field rather than producing wrong scores. Any change to a weight, band or cap must bump the version.

### Critical caps

A weighted average hides disasters. Certain findings cap a dimension regardless of everything else:

| Finding | Cap |
|---|---|
| Live secret committed | Security 30 |
| Dependency with a known critical, exploitable vulnerability | Security 40 |
| No tests at all | Reliability 30 |
| Runtime past end of life | Modernity 50 |

### Overall score and verdict

The overall score is the weighted mean of the six dimensions. The verdict reads from the overall score and names the weakest dimension:

| Overall | Verdict |
|---|---|
| 80 and above | Healthy |
| 60 to 79 | Keep building, watch *weakest* |
| 40 to 59 | Fix *weakest* before building more |
| Below 40 | Major work needed |

### Confidence

Each score carries a confidence figure: how much of the repo was analysed, and how much repeated AI judgements disagreed. Shown as `72 ±3` in the terminal and in full in JSON.

## Architecture

```
measure  →  judge  →  score  →  report
```

1. **Measure** (deterministic). Parse every file with [tree-sitter](https://tree-sitter.github.io/), which covers more than 100 languages, for size, complexity, duplication and structure. Read git history for churn and ownership. Call established tools for the rest: [gitleaks](https://github.com/gitleaks/gitleaks) for secrets, [osv-scanner](https://github.com/google/osv-scanner) for vulnerable dependencies, and [endoflife.date](https://endoflife.date) for runtime support status.
2. **Judge** (AI, bounded). Only for what measurement cannot see: whether claimed features exist, whether auth is enforced, whether conventions are consistent. Each judgement is a fixed question with a fixed answer shape, and every answer must cite file and line. Citations are checked against the repo; an answer whose citation does not exist is discarded.
3. **Score** (deterministic). Plain functions turn measurements and judgements into scores, using a versioned rubric file. No I/O, fully unit tested.
4. **Report.** Terminal, JSON (versioned schema), HTML with the radar chart, and SARIF so findings appear in GitHub code scanning.

### Who runs the AI

The judging step does not call a model itself. The CLI writes the questions and the evidence for each one; the agent running the skill answers them; the CLI validates the answers and scores. This means:

- no API key, and it works with whichever agent the user already has;
- the scoring maths never depends on the model.

A standalone mode with an API key, for CI, comes later.

### Repeatability

- Measurement is deterministic.
- Judgements are cached by the content hash of the evidence, so unchanged code is not re-judged.
- Each new judgement runs three times; the median is used and the spread feeds the confidence figure.
- The rubric is versioned. Scores from different rubric versions are never compared without a warning.

## Accuracy

Precision matters more than coverage. Before any release:

- **Planted-problem fixtures.** Small repos with known, deliberate issues. Appraise must find them and score them where expected.
- **Stability check.** Scoring the same commit five times must vary by 3 points or less on every dimension.
- **Reference repos.** Well-known open source projects, checked by hand for sensible results.
- **Self-scan.** Appraise scores itself as part of `scripts/check.py`, which fails below 85 on any dimension.

## Packaging

- **Python CLI**, installed with `uv tool install repoappraise` or `pipx install repoappraise`, which provide the `appraise` command. Python because it is the most readable option and has mature tree-sitter bindings.
- **Agent Skill** (`SKILL.md`, per the [Agent Skills standard](https://agentskills.io)), so the same skill works across agents.
- Shell scripts are avoided: they do not run on Windows.

## Licensing

Appraise is MIT. Ideas may come from anywhere; code may only be copied from MIT or Apache-2.0 sources, with attribution recorded in [NOTICE](../NOTICE).

| Project | Licence | Policy |
|---|---|---|
| aislop, lizard, jscpd, gitleaks, tree-sitter | MIT | Copy allowed, keep notice |
| osv-scanner, OpenSSF Scorecard | Apache-2.0 | Copy allowed, keep notice |
| semgrep | LGPL-2.1 | Call as an external tool only |
| repowise | AGPL-3.0 | Ideas only, no code |
| desloppify | Non-standard | Ideas only, no code |

## Prior art

- [repowise](https://github.com/repowise-dev/repowise): deterministic per-file health scores validated against bug history, and a ranked fix-first queue.
- [aislop](https://github.com/scanaislop/aislop): deterministic 0 to 100 score for AI-generated code patterns, multi-agent integration.
- [desloppify](https://github.com/peteromallet/desloppify): mechanical checks plus LLM review, with a fix queue.
- [OpenSSF Scorecard](https://github.com/ossf/scorecard): supply-chain security checks.
- [Quodeq](https://pypi.org/project/quodeq/): AI-driven scores on six ISO 25010 quality dimensions, using a coding agent as its engine. Review before building the judging step.

None of these score fit for purpose, modernity or AI readiness, or combine security, maintainability and reliability into one view. That is the gap Appraise fills.

## Open questions

- Final weights for each profile, after calibration on real repos.
- How to estimate fix effort for quick wins: fixed per rule, or judged.
- Combined score across repos: weight by size, by criticality, or let the user choose.
- Whether to include git-history secrets by default (slow on large repos).
