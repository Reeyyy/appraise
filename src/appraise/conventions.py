"""Whether each main language's style is set by a linter or formatter, and enforced.

A tool counts as configured when its config file exists or the project's
manifest names it. Go and Rust ship their formatters, so they always are. A
tool counts as enforced when CI, a pre-commit hook or a script either one runs
names it: a convention nothing checks drifts.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import PurePosixPath

from appraise.inventory import Repo
from appraise.model import Assessment
from appraise.practices import CI_PATHS
from appraise.rubric import Rubric

CRITERION = "ai_readiness.conventions"
MAIN_SHARE = 0.1
"""A language with at least this share of the code needs its style enforced."""
HOOKS = (".pre-commit-config.yaml", "lefthook.yml", ".lefthook.yml")


@dataclass(frozen=True)
class Tooling:
    files: tuple[str, ...]
    """Config file names, matched at any depth; a trailing * matches any extension."""
    manifests: tuple[str, ...]
    """Files that may name the tools, as dependencies or config sections."""
    names: str
    """The tools' names and commands, as a pattern."""
    built_in: bool = False


TOOLING: Mapping[str, Tooling] = {
    "Python": Tooling(
        ("ruff.toml", ".ruff.toml", ".flake8", ".pylintrc", "pylintrc"),
        ("pyproject.toml", "setup.cfg", "tox.ini", "requirements-dev.txt"),
        r"ruff|black|flake8|pylint",
    ),
    "JavaScript": Tooling(
        (
            "eslint.config.*",
            ".eslintrc*",
            ".prettierrc*",
            "prettier.config.*",
            "biome.json*",
            ".oxlintrc.json",
        ),
        ("package.json",),
        r"eslint|prettier|biome|oxlint|\bxo\b|standard",
    ),
    "Go": Tooling((".golangci.*",), (), r"gofmt|go vet|golangci|staticcheck", built_in=True),
    "Rust": Tooling(
        ("rustfmt.toml", ".rustfmt.toml", "clippy.toml"),
        (),
        r"cargo fmt|clippy|rustfmt",
        built_in=True,
    ),
    "Ruby": Tooling((".rubocop.yml", ".standard.yml"), ("Gemfile",), r"rubocop|standardrb"),
    "PHP": Tooling(
        ("phpcs.xml*", ".php-cs-fixer*", "phpstan.neon*", "pint.json"),
        ("composer.json",),
        r"phpcs|php-cs-fixer|phpstan|pint|psalm",
    ),
    "Java": Tooling(
        (),
        ("build.gradle", "build.gradle.kts", "pom.xml"),
        r"checkstyle|spotless|pmd|spotbugs|errorprone",
    ),
    "Kotlin": Tooling(
        (".editorconfig",), ("build.gradle", "build.gradle.kts"), r"ktlint|detekt|spotless"
    ),
    "C#": Tooling((".editorconfig",), (), r"dotnet format|StyleCop"),
    "Swift": Tooling((".swiftlint.yml", ".swiftformat"), (), r"swiftlint|swiftformat"),
    "C": Tooling((".clang-format", ".clang-tidy"), (), r"clang-format|clang-tidy"),
    "C++": Tooling((".clang-format", ".clang-tidy"), (), r"clang-format|clang-tidy"),
    "Dart": Tooling(("analysis_options.yaml",), (), r"dart (?:analyze|format)|flutter analyze"),
    "Elixir": Tooling((".formatter.exs", ".credo.exs"), (), r"mix format|credo"),
}
"""TypeScript shares JavaScript's tools."""
_RUN = re.compile(r"[\w./-]+\.(?:py|sh|js|ts|mjs)\b|\bmake\b|\b(?:npm|pnpm|yarn|bun) (?:run )?\w+")


def check_conventions(repo: Repo, rubric: Rubric) -> Assessment | None:
    """Assess each main language's tooling. None when no main language has known tools."""
    main = _main_languages(repo)
    if not main:
        return None
    enforcing = _enforcing(repo)
    findings = []
    for language in main:
        tooling = TOOLING[language]
        name = "JavaScript and TypeScript" if language == "JavaScript" else language
        if not _configured(repo, tooling):
            message = f"No linter or formatter set up for {name}"
            findings.append(
                rubric.penalties["no_linter"].finding(CRITERION, message, effort="small")
            )
        elif not re.search(tooling.names, enforcing):
            message = f"{name} style isn't enforced: run its linter in CI or a pre-commit hook"
            findings.append(
                rubric.penalties["lint_not_enforced"].finding(CRITERION, message, effort="small")
            )
    done = len(main) - len(findings)
    summary = f"Style set and enforced for {done} of {len(main)} main languages"
    return Assessment(CRITERION, "measured", summary, tuple(findings))


def _main_languages(repo: Repo) -> list[str]:
    """Languages with known tools and a fair share of the code; TypeScript counts as JavaScript."""
    source = [f for f in repo.code if not f.is_test]
    total = sum(f.lines for f in source)
    shares: dict[str, int] = {}
    for file in source:
        language = "JavaScript" if file.language == "TypeScript" else file.language or ""
        if language in TOOLING:
            shares[language] = shares.get(language, 0) + file.lines
    return sorted(lang for lang, lines in shares.items() if lines >= MAIN_SHARE * total)


def _configured(repo: Repo, tooling: Tooling) -> bool:
    if tooling.built_in:
        return True
    for path in repo.paths:
        name = PurePosixPath(path).name
        if any(name == f or (f.endswith("*") and name.startswith(f[:-1])) for f in tooling.files):
            return True
    return any(re.search(tooling.names, repo.read(path)) for path in repo.named(*tooling.manifests))


def _enforcing(repo: Repo) -> str:
    """What CI and hooks run, with the scripts, Makefiles and package scripts they call."""
    texts = [repo.read(p) for p in sorted(repo.paths) if CI_PATHS.match(p)]
    texts += [repo.read(p) for p in repo.named(*HOOKS)]
    texts += [repo.read(p) for p in repo.paths if p.startswith(".husky/")]
    called = set()
    for text in texts:
        for match in _RUN.finditer(text):
            run = match.group(0)
            if run == "make":
                called.update(repo.named("Makefile"))
            elif run.split()[0] in ("npm", "pnpm", "yarn", "bun"):
                called.update(repo.named("package.json"))
            else:
                called.update(
                    p for p in repo.paths if p == run.removeprefix("./") or p.endswith(f"/{run}")
                )
    return "\n".join([*texts, *(repo.read(p) for p in sorted(called))])
