from collections.abc import Callable, Mapping

import pytest

from appraise.inventory import Repo
from appraise.profile import Detected, detect

type MakeRepo = Callable[[Mapping[str, str]], Repo]

PY = {"app.py": "x = 1\n"}


@pytest.mark.parametrize(
    ("files", "expected"),
    [
        pytest.param(
            {**PY, "pyproject.toml": '[project]\ndependencies = ["fastapi>=0.110", "typer"]\n'},
            Detected("web_service", "Python", "FastAPI"),
            id="web-framework-outranks-cli-library",
        ),
        pytest.param(
            {"index.js": "x\n", "package.json": '{"dependencies": {"react": "^19"}}'},
            Detected("web_app", "JavaScript", "React"),
            id="react",
        ),
        pytest.param(
            {"api.go": "x\n", "go.mod": "module x\n\nrequire github.com/gin-gonic/gin v1.10.0\n"},
            Detected("web_service", "Go", "Gin"),
            id="go-module",
        ),
        pytest.param(
            {"src/lib.rs": "x\n", "Cargo.toml": '[dependencies]\naxum = "0.8"\n'},
            Detected("web_service", "Rust", "Axum"),
            id="cargo-key",
        ),
        pytest.param(
            {**PY, "pyproject.toml": '[project]\ndescription = "Next steps for react"\n'},
            Detected("library", "Python", None),
            id="names-in-prose-are-not-dependencies",
        ),
        pytest.param(
            {**PY, "pyproject.toml": '[project]\n\n[project.scripts]\ntool = "app:main"\n'},
            Detected("cli", "Python", None),
            id="entry-point",
        ),
        pytest.param(
            {"cmd/main.go": "package main\n\nfunc main() {}\n"},
            Detected("cli", "Go", None),
            id="go-main",
        ),
        pytest.param(
            {"src/lib.rs": "pub fn f() {}\n"}, Detected("library", "Rust", None), id="rust-lib"
        ),
        pytest.param(
            {**PY, "main.tf": 'resource "x" "y" {}\n' * 5},
            Detected("infrastructure", "Terraform", None),
            id="infrastructure",
        ),
        pytest.param(
            {**PY, "examples/demo/requirements.txt": "flask\n"},
            Detected("general", "Python", None),
            id="example-manifests-are-not-the-repository",
        ),
        pytest.param(
            {"pkg/domain.go": "package main\n\nfunc main() {}\n"},
            Detected("general", "Go", None),
            id="only-main-files-are-entry-points",
        ),
        pytest.param(PY, Detected("general", "Python", None), id="general"),
        pytest.param({"README.md": "# Hi\n"}, Detected("general", None, None), id="no-code"),
    ],
)
def test_detects_profile_language_and_framework(
    make_repo: MakeRepo, files: dict[str, str], expected: Detected
) -> None:
    assert detect(make_repo(files)) == expected


def test_tests_do_not_decide_the_language(make_repo: MakeRepo) -> None:
    repo = make_repo({"lib.py": "x = 1\n", "tests/test_lib.js": "x\n" * 50})

    assert detect(repo).language == "Python"
