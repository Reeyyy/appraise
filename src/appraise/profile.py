"""What kind of repository this is: its main language, framework and profile.

The profile decides which criteria apply and how much each dimension counts.
It is read from manifests and entry points, never guessed from names.
"""

import re
from collections import Counter
from dataclasses import dataclass

from appraise.inventory import Repo

MANIFESTS = (
    "pyproject.toml", "setup.py", "requirements.txt", "package.json", "go.mod", "Cargo.toml",
    "Gemfile", "composer.json", "pom.xml", "build.gradle", "build.gradle.kts",
)  # fmt: skip

# Dependency name, display name, profile. Earlier entries win, so a web
# framework outranks a CLI library used by the same project.
FRAMEWORKS = (
    ("next", "Next.js", "web_app"),
    ("nuxt", "Nuxt", "web_app"),
    ("@sveltejs/kit", "SvelteKit", "web_app"),
    ("@angular/core", "Angular", "web_app"),
    ("django", "Django", "web_service"),
    ("fastapi", "FastAPI", "web_service"),
    ("flask", "Flask", "web_service"),
    ("@nestjs/core", "NestJS", "web_service"),
    ("express", "Express", "web_service"),
    ("fastify", "Fastify", "web_service"),
    ("hono", "Hono", "web_service"),
    ("github.com/gin-gonic/gin", "Gin", "web_service"),
    ("github.com/labstack/echo", "Echo", "web_service"),
    ("github.com/gofiber/fiber", "Fiber", "web_service"),
    ("actix-web", "Actix Web", "web_service"),
    ("axum", "Axum", "web_service"),
    ("org.springframework.boot", "Spring Boot", "web_service"),
    ("rails", "Rails", "web_service"),
    ("laravel/framework", "Laravel", "web_service"),
    ("react", "React", "web_app"),
    ("vue", "Vue", "web_app"),
    ("svelte", "Svelte", "web_app"),
    ("typer", "Typer", "cli"),
    ("click", "Click", "cli"),
    ("github.com/spf13/cobra", "Cobra", "cli"),
    ("clap", "clap", "cli"),
    ("commander", "Commander", "cli"),
    ("yargs", "yargs", "cli"),
)
INFRASTRUCTURE_LANGUAGES = {"Terraform", "Shell", "PowerShell"}
_ENTRY_POINTS = re.compile(
    r"^\[project\.scripts\]|^\[\[bin\]\]|\"bin\"\s*:|^func main\(\)|^fn main\(\)", re.M
)
MAINS = {"main.go", "main.rs"}
"""Entry points whose code shows a command-line tool."""
_ASIDE = re.compile(r"(^|/)(examples?|samples?|fixtures?|tests?|testdata|docs?)/")
"""Folders whose manifests describe a demo or a test case, not the repository itself."""
_DEPENDENCY = r"""(?:^\s*|(?<=["'>])|(?<=require )){}(?=["'<>=~!;\[]|\s*[=<>~!]|\s+v\d|\s*$)"""
"""A name where a manifest lists a dependency: quoted, or followed by a version."""
_LIBRARY = re.compile(r"^\[project\]|^\[lib\]|\"(main|exports)\"\s*:|^module ", re.M)


@dataclass(frozen=True)
class Detected:
    profile: str
    language: str | None
    framework: str | None


def detect(repo: Repo) -> Detected:
    """Work out the repository's main language, framework and profile."""
    source = [file for file in repo.code if not file.is_test]
    lines = Counter[str | None]()
    for file in source:
        lines[file.language] += file.lines
    language = max(lines, key=lines.__getitem__, default=None)

    manifests = {
        path: repo.read(path) for path in repo.named(*MANIFESTS) if not _ASIDE.search(path)
    }
    if found := _framework("\n".join(manifests.values()).lower()):
        framework, profile = found
        return Detected(profile, language, framework)

    total = sum(lines.values())
    infrastructure = sum(lines[name] for name in INFRASTRUCTURE_LANGUAGES)
    if total and infrastructure * 2 > total:
        return Detected("infrastructure", language, None)
    mains = [repo.read(file.path) for file in source if file.path.rpartition("/")[2] in MAINS]
    if _ENTRY_POINTS.search("\n".join([*manifests.values(), *mains])):
        return Detected("cli", language, None)
    if _LIBRARY.search("\n".join(manifests.values())) or "src/lib.rs" in repo.paths:
        return Detected("library", language, None)
    return Detected("general", language, None)


def _framework(dependencies: str) -> tuple[str, str] | None:
    """The first known framework among the dependencies, and the profile it implies."""
    for name, framework, profile in FRAMEWORKS:
        if re.search(_DEPENDENCY.format(re.escape(name)), dependencies, re.M):
            return framework, profile
    return None
