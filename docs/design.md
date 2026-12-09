# Design

## Problem

Code is now written faster than people can read it. Reviewers skim, ask an AI for a summary, and hope. There is no quick, trustworthy answer to "is this repo any good, and where is it weakest?"

## Goals

- **Numbers first.** Every dimension is a score from 0 to 100. Prose only on request.
- **Repeatable.** The same commit scored twice gives the same numbers. An agent's answers are tied to the commit they judged, so they never drift onto code they didn't see.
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

Laid out like a pytest run: an opening rule, a one-line summary of what the repo is, a dotted line per dimension with its score and band, the top quick wins and any notes in their own sections, then a closing rule in the band's colour with the overall score, the verdict and the time taken.

The summary line gives the repository's name, main language, framework and profile, size, age, contributor count and recent activity:

```
shop · Python · FastAPI web service · 42k lines · 3 yrs old · 4 contributors · active this week
```

Commits that share an author email or name are one contributor, after the repository's `.mailmap`, so someone who commits from a work and a personal address counts once.

While a person watches at a terminal, a progress line per dimension comes first, as pytest shows each test file: a mark per criterion as it's settled, `.` when it was assessed and `s` when it was skipped, and how far through the whole scan it is at the right edge. Checks run side by side, so a mark waits for every criterion before it in rubric order, and a slow check holds its line. Piped output and `--json` show no progress.

```
Security ......                                                  [ 24%]
Maintainability ......                                           [ 45%]
```

### Multiple repos

`appraise <path> <path> ...` scans several repos and shows one row of scores per repo. `appraise all` does the same for every repo in a folder and its subfolders, up to three levels down. A combined score across repos comes later, once single-repo accuracy is proven.

### Colour bands

| Band | Range |
|---|---|
| Green | 80 to 100 |
| Yellow | 60 to 79 |
| Amber | 40 to 59 |
| Red | 0 to 39 |

### Details

`appraise details <dimension>` lists each criterion's score and weight, and under it the findings behind it, each with its penalty and file:line. A criterion that was not assessed says why, and what would fix that.

### Quick wins

`appraise quick-wins` ranks open findings by points gained per unit of effort, ten by default or as many as `--limit` asks for. The gain is exact, not estimated: the scorer is a pure function, so it rescores with each finding resolved and reports the difference. When fixing one finding alone recovers nothing, because its criterion is already at 0 or another finding holds the same cap, every finding of that kind is one win, shown as the first with how many more are like it (`findings` in the JSON). The JSON report carries the top three, with the overall score once all three are fixed and the exact points they add; the scan shows that teaser. Scores before and after a fix are exact too, so a gain that rounding would hide still shows, as 98.2 → 98.4.

## Dimensions

Default weights are below; repo profiles adjust them. All weights will be calibrated against real repos before the first release.

| Dimension | Weight | Question | Criteria |
|---|---|---|---|
| Security | 20 | Can it be attacked? | Secrets in code or history, known-vulnerable dependencies, static analysis findings, auth and access control, injection, unsafe configuration, supply chain (pinned CI actions, lockfiles) |
| Maintainability | 20 | Can it keep being worked on? | Complexity, function length, duplication, dead code, coupling and dependency cycles, change hotspots (frequently changed and complex) |
| Reliability | 15 | Will it break? | Test presence and the size of the tests against the code, test quality (real assertions, not mocking everything), error handling, CI running tests |
| Fit for purpose | 15 | Does it do what it says, and only that? | Claimed features found in code, claimed features covered by tests, no features beyond the stated purpose, documented setup that works |
| Modernity | 15 | How dated is it? | Runtime end-of-life status, dependency age, deprecated APIs and patterns |
| AI readiness | 15 | How well can agents work in it? | Type coverage, documentation and agent instruction files, convention consistency, file sizes that fit in context, test speed |

**No README.** Fit for purpose normally checks the claims in the README and docs. When there are none, the purpose is inferred from the code and the output says so. The missing docs cost points in AI readiness, not here.

**Language support.** Models work better in widely used languages. This will be shown as an information line, for example `Rust: good model support`, and not scored, so good code in a less common language is not penalised.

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

Dimensions, criteria and their weights, profiles, colour bands, critical caps and what each finding costs all live in one versioned file, [`src/appraise/rubric.toml`](../src/appraise/rubric.toml). Loading it checks every rule (weights add up to 100, bands cover 0 to 100, every reference exists, including the cap each penalty triggers), so a mistake fails with a message naming the exact field rather than producing wrong scores. Any change to a weight, band, cap or penalty must bump the version.

### Critical caps

A weighted average hides disasters. Certain findings cap a dimension regardless of everything else. Scoring refuses a finding whose cap is not in the rubric for that finding's dimension, rather than quietly ignoring it:

| Finding | Cap |
|---|---|
| Secret committed in current code | Security 30 |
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

### How a score is calculated

Every check produces findings, and each finding costs its criterion some points: a criterion scores 100 less its penalties, never below 0. Most measured criteria set penalties so that a tolerated share of offenders reaches 0 (for example a fifth of all functions being too complex), and every offender costs the same. A few, such as an unlocked manifest or an oversized file, cost a fixed amount each. A dimension is the weighted mean of its assessed criteria, then any critical cap applies. Because a score is pure arithmetic over findings, a quick win's gain is exact: Appraise removes the finding and scores again.

The rubric prices every finding that is not counted per offender. A scanned or judged finding costs a fixed amount for its severity (critical 40, high 20, medium 8, low 3). A measured finding that is simply present or absent, such as no README or an unpinned CI action, costs what the rubric sets for its kind, and the rubric also gives it a severity and, where one applies, a cap.

Every finding has a severity: critical, high, medium or low. Severity says how bad a finding is, separately from what it costs, and the JSON report carries it so agents and scripts can sort or filter by it. Findings counted per offender, such as complex functions, are low; too little test code is medium.

### Coverage

A criterion with nothing to look at, or one the agent has not judged yet, is not assessed. Its weight is shared among the rest of its dimension, as for a criterion that does not apply, but unlike that case it lowers coverage: the share of weight that was assessed. Coverage below 100% is shown next to the score, so a high score from little evidence never looks like a high score from a full scan.

When a check could have assessed a criterion but couldn't, the criterion carries the reason, and the fix when there is one: a scanner that couldn't be downloaded or failed, endoflife.date or deps.dev unreachable, a test suite whose dependencies aren't installed, or a question no agent has answered yet. The JSON report gives it as `criteria[].reason`, `appraise details` shows it beside the criterion, and the scan lists each distinct reason once. The report's `notes` are kept for limits on the scan as a whole, such as git being unable to read the repository.

## Architecture

```
measure  →  judge  →  score  →  report
```

1. **Measure** (deterministic). [lizard](https://github.com/terryyin/lizard) measures function length and complexity in more than 30 languages; duplication is found by hashing runs of lines. Read git history for churn and contributors. Call established tools for the rest: [gitleaks](https://github.com/gitleaks/gitleaks) for secrets, [osv-scanner](https://github.com/google/osv-scanner) for vulnerable dependencies, [opengrep](https://github.com/opengrep/opengrep) for unsafe code, injection and unsafe settings, [endoflife.date](https://endoflife.date) for runtime support and [deps.dev](https://deps.dev) for dependency age. Python is read with its own parser, and JavaScript, TypeScript and Go with patterns, for import cycles, unused code, swallowed errors, tests without assertions and type hints. Each check declares the criteria it assesses, and they all run side by side.
2. **Judge** (AI, bounded). Only for what measurement cannot see: whether claimed features exist, whether auth is enforced, whether the code relies on deprecated APIs. A criterion a check measured is never asked. Each judgement is a fixed question with a fixed answer shape, and every answer must cite file and line. Citations are checked against the repo; an answer whose citation does not exist is discarded.
3. **Score** (deterministic). Plain functions turn measurements and judgements into scores, using a versioned rubric file. No I/O, fully unit tested.
4. **Report.** The JSON report (versioned schema) is the one contract: it carries the scores, every finding, why each unassessed criterion was not assessed, the repository's description and the best quick wins with the overall score once they are fixed. The terminal display for people is rendered from it, never from internal objects, and `--json` prints it for agents and scripts, so both see the same facts. Everything stays in the terminal: there is no HTML page or other file output.

### Measured precisely, or not at all

A measured criterion replaces the agent's judgement, so it has to be at least as trustworthy. Each check counts only what it can tell for certain and leaves the rest to the agent:

- **opengrep** counts rules that report a likely vulnerability with medium or high confidence, plus disabled certificate checks and unsafe deserialisation. Rules that only point at code worth auditing are left out, and a line several rules flag for the same weakness counts once. Tests, examples and docs are skipped: their shortcuts don't ship.
- **Secrets** found in tests, examples or docs are most likely samples, such as a test certificate's key, so each costs a little and triggers no cap. Anywhere else, a secret in current code caps Security.
- **Vulnerable dependencies** count once per package, at its worst vulnerability, since one upgrade fixes them all. Manifests in tests, examples or docs belong to demos, not the repository.
- **Dead code** is a top-level function or class whose name appears nowhere else in the repository, in code, config or docs. A library's public names are its interface, so only its private ones count.
- **Import cycles** count only imports that run when a module loads; an import inside a function or under `TYPE_CHECKING` is how cycles are broken.
- **Swallowed errors** are handlers that catch everything and do nothing. A comment in the handler, or catching one specific error, is a decision and isn't counted.
- **Conventions** need each main language's linter or formatter configured and run by CI, a pre-commit hook or a script either one calls.

Minified and bundled code, recognised by lines averaging over 200 characters, isn't written code and never counts.

### Tools Appraise downloads

gitleaks, osv-scanner, opengrep and opengrep's rules are pinned in [`tools.toml`](../src/appraise/tools.toml), one release each, with the SHA-256 digest of every download. On first use each is fetched into `~/.cache/appraise/tools/<name>-<version>`, checked against its digest before anything in it runs, and unpacked into a staging folder that is renamed into place only when complete. Zip paths that would escape the folder are refused. Moving a pin fetches the new release alongside the old one. When a download isn't possible, a copy on PATH is used; when there is none, the criterion is not assessed and says why.

### Running the tests

`--run-tests` runs each ecosystem's suite from its shallowest manifest with its usual command and times it. Up to a minute earns full marks for test speed, falling to none at ten minutes, when the suite is stopped. A failing suite costs half, as tests an agent can't run on their own are little help to it. Appraise installs nothing; a suite whose dependencies are missing says how to install them. Running tests runs the repository's code, so it never happens unasked.

### Who runs the AI

The judging step does not call a model itself. The CLI writes the questions and the answer format; the agent running the skill answers them from the code; the CLI validates the answers and scores. This means:

- no API key, and it works with whichever agent the user already has;
- the scoring maths never depends on the model.

A standalone mode with an API key, for CI, comes later.

### Repeatability

- Measurement is deterministic.
- Judgements are saved in `.appraise/answers.json` with the commit they were made for, and reused until the code changes. Answers for another commit are ignored, never silently mixed in.
- A judgement only produces findings. Severities map to fixed penalties, so the model never chooses a score.
- The rubric is versioned, and every report records the version it was scored with, so scores from different versions are never mistaken for each other.

## Accuracy

Precision matters more than coverage. Before any release:

- **Planted-problem fixtures.** Small repos with known, deliberate issues. Appraise must find them and score them where expected.
- **Stability check.** Scoring the same commit five times must vary by 3 points or less on every dimension.
- **Reference repos.** Well-known open source projects, checked by hand for sensible results.
- **Self-scan.** Appraise scores itself as part of `scripts/check.py`, which fails below 85 on any assessed dimension.

## Packaging

- **Python CLI**, published on PyPI as `repoappraise` from the first release (the bare name is taken) and installed with `uv tool install repoappraise` or `pipx install repoappraise`, which provide the `appraise` command. Until then it installs from GitHub. Python because it is the most readable option and has mature code analysis libraries.
- **Agent Skill** (`SKILL.md`, per the [Agent Skills standard](https://agentskills.io)), so the same skill works across agents.
- Shell scripts are avoided: they do not run on Windows.

## Licensing

Appraise is MIT. Ideas may come from anywhere; code may only be copied from MIT or Apache-2.0 sources, with attribution recorded in [NOTICE](../NOTICE).

| Project | Licence | Policy |
|---|---|---|
| aislop, lizard, jscpd, gitleaks | MIT | Copy allowed, keep notice |
| osv-scanner, OpenSSF Scorecard | Apache-2.0 | Copy allowed, keep notice |
| opengrep | LGPL-2.1 | Downloaded and run as an external tool only |
| opengrep-rules | LGPL-2.1 with Commons Clause | Downloaded at runtime, never bundled or copied |
| repowise | AGPL-3.0 | Ideas only, no code |
| desloppify | Non-standard | Ideas only, no code |

## Prior art

- [repowise](https://github.com/repowise-dev/repowise): deterministic per-file health scores validated against bug history, and a ranked fix-first queue.
- [aislop](https://github.com/scanaislop/aislop): deterministic 0 to 100 score for AI-generated code patterns, multi-agent integration.
- [desloppify](https://github.com/peteromallet/desloppify): mechanical checks plus LLM review, with a fix queue.
- [OpenSSF Scorecard](https://github.com/ossf/scorecard): supply-chain security checks.
- [Quodeq](https://pypi.org/project/quodeq/): AI-driven scores on six ISO 25010 quality dimensions, using a coding agent as its engine.

None of these score fit for purpose, modernity or AI readiness, or combine security, maintainability and reliability into one view. That is the gap Appraise fills.

## Open questions

- Final weights for each profile, after calibration on real repos.
- Whether fix effort for quick wins, now fixed per rule for measured findings and judged for the agent's, needs calibrating.
- Combined score across repos: weight by size, by criticality, or let the user choose.
- Whether reading git history for secrets, done by default for a whole repository, should become optional on very large ones.
