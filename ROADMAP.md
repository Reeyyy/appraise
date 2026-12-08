# Roadmap

## v0.1: score one repo

### Foundations
- [ ] Project layout, `pyproject.toml`, uv, ruff, mypy (strict), pytest, CI
- [ ] Rubric file: dimensions, criteria, weights, bands, caps, version
- [ ] JSON output schema, versioned

### Measure
- [ ] File inventory from `git ls-files`, language detection
- [ ] tree-sitter metrics: function and file size, complexity, nesting
- [ ] Duplication
- [ ] Git history: churn, hotspots, ownership
- [ ] Secrets via gitleaks
- [ ] Vulnerable dependencies via osv-scanner
- [ ] Runtime and framework end-of-life via endoflife.date
- [ ] Test and CI detection

### Judge
- [ ] Question set for fit for purpose, auth, error handling, conventions
- [ ] Evidence bundles per question
- [ ] Answer validation: schema and citation checks
- [ ] Cache by evidence hash, median of three runs

### Score
- [ ] Criterion scoring functions
- [ ] Critical caps
- [ ] Overall score and verdict
- [ ] Confidence figure

### Report
- [ ] Terminal: bars, colours, verdict
- [ ] `details <dimension>`
- [ ] `quick-wins` with exact gains
- [ ] HTML report with radar chart
- [ ] SARIF

### Agent integration
- [ ] `SKILL.md` following the Agent Skills standard
- [ ] Tested in Claude Code, OpenCode, VS Code / Copilot, Codex, Cursor

### Accuracy
- [ ] Planted-problem fixture repos
- [ ] Stability check: five runs, 3 points or less of variation
- [ ] Reference repos checked by hand
- [ ] Self-scan in CI, 85 minimum on every dimension
- [ ] Trial on personal and work repos

## Later
- Multiple repos with a combined rollup
- Standalone mode with an API key, for CI
- PR mode: score change caused by a pull request
- GitHub Action and README badge
- Score history and trends
