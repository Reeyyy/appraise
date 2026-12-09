import io
import json
import urllib.error
from collections.abc import Callable, Mapping
from email.message import Message
from pathlib import Path

import pytest

from appraise import freshness
from appraise.inventory import Repo
from appraise.model import Assessment, NotAssessed

type MakeRepo = Callable[[Mapping[str, str]], Repo]

FETCH = freshness.fetch_latest  # the real one: conftest keeps every other test offline
LATEST = {
    ("pypi", "requests"): "2.32.3", ("pypi", "django"): "5.2.1", ("pypi", "fastapi"): "0.115.0",
    ("pypi", "pytest"): "8.3.0", ("pypi", "black"): "25.1.0", ("pypi", "flask"): "3.1.0",
    ("npm", "react"): "19.1.0", ("npm", "vite"): "6.3.0", ("npm", "@types/node"): "22.0.0",
    ("cargo", "serde"): "1.0.200", ("cargo", "tokio"): "1.40.0", ("cargo", "rand"): "0.9.0",
    ("go", "github.com/gorilla/mux"): "v1.8.1",
}  # fmt: skip
MANIFESTS = {
    "pyproject.toml": """[project]
dependencies = ["requests>=2.20", "django>=3.2,<6", "fastapi[all]>=0.100 ; python_version>'3'"]

[dependency-groups]
dev = ["pytest", { include-group = "docs" }]

[tool.poetry.dependencies]
python = "^3.12"
flask = { version = "^1.0" }

[tool.poetry.group.lint.dependencies]
black = "^22.1"
""",
    "uv.lock": '[[package]]\nname = "Django"\nversion = "3.2.25"\n\n[[package]]\nname = "x"\n',
    "web/package.json": json.dumps(
        {
            "dependencies": {"react": "^16.14.0", "local": "workspace:*", "odd": 3},
            "devDependencies": {"vite": "^5.0.0", "@types/node": "*"},
        }
    ),
    "web/package-lock.json": json.dumps(
        {
            "packages": {
                "": {},
                "node_modules/react": {"version": "17.0.2"},
                "node_modules/a/node_modules/react": {"version": "1.0.0"},
            },
        }
    ),
    "Cargo.toml": """[dependencies]
serde = "1.0"
tokio = { version = "0.2", features = ["full"] }
mine = { path = "../mine" }
dice = { package = "rand", version = "0.6" }
""",
    "Cargo.lock": '[[package]]\nname = "serde"\nversion = "1.0.100"\n',
    "go.mod": "module x\n\nrequire (\n\tgithub.com/gorilla/mux v1.8.0\n"
    "\tgolang.org/x/net v0.1.0 // indirect\n)\n",
}


def latest(system: str, name: str) -> str | None:
    return LATEST.get((system, name.lower()))


def test_dependencies_more_than_a_release_line_behind_are_found(make_repo: MakeRepo) -> None:
    result = freshness.check_freshness(make_repo(MANIFESTS), latest)

    assert isinstance(result, Assessment)
    found = {f.message: (f.file, f.line) for f in result.findings}
    assert found == {
        "django 3.2.25 is 2 major versions behind 5.2.1": ("pyproject.toml", 2),
        "fastapi 0.100 is 15 minor versions behind 0.115.0": ("pyproject.toml", 2),
        "flask 1.0 is 2 major versions behind 3.1.0": ("pyproject.toml", 9),
        "black 22.1 is 3 major versions behind 25.1.0": ("pyproject.toml", 12),
        "react 17.0.2 is 2 major versions behind 19.1.0": ("web/package.json", 1),
        "rand 0.6 is 3 minor versions behind 0.9.0": ("Cargo.toml", 5),
    }
    assert result.summary == "6 of 13 direct dependencies more than a major version behind"
    assert {round(f.penalty, 1) for f in result.findings} == {15.4}


def test_each_release_line_is_a_major_version_or_a_minor_one_below_1() -> None:
    assert freshness.lines_behind("1.9.0", "3.0.0") == 2
    assert freshness.lines_behind("0.2", "1.40.0") == 1
    assert freshness.lines_behind("0.6.1", "0.9.0") == 3
    assert freshness.lines_behind(None, "9.0.0") == 0
    assert freshness.lines_behind("main", "9.0.0") == 0


def test_a_few_dependencies_cost_at_most_a_quarter_each(make_repo: MakeRepo) -> None:
    repo = make_repo({"requirements.txt": "# pinned\n-r base.txt\n\nrequests==0.9\nRequests==2\n"})

    result = freshness.check_freshness(repo, latest)

    assert isinstance(result, Assessment)
    (finding,) = result.findings
    assert (finding.penalty, finding.line) == (25, 4)


def test_without_dependencies_or_answers_there_is_nothing_to_assess(make_repo: MakeRepo) -> None:
    assert freshness.check_freshness(make_repo({"app.py": "x\n"}), latest) is None
    unknown = make_repo({"requirements.txt": "private-thing==1.0\n"})
    assert freshness.check_freshness(unknown, latest) is None


def test_offline_it_says_why_and_a_partial_answer_still_counts(make_repo: MakeRepo) -> None:
    repo = make_repo({"requirements.txt": "requests==1.0\ndjango==1.0\nflask==3.0\n"})

    def offline(*_: str) -> str:
        raise OSError

    def flaky(system: str, name: str) -> str | None:
        if name == "requests":
            raise OSError
        if name == "django":
            raise ValueError
        return latest(system, name)

    assert freshness.check_freshness(repo, offline) == NotAssessed(
        freshness.CRITERION,
        "couldn't reach deps.dev to check the dependencies",
        "Connect and scan again",
    )
    result = freshness.check_freshness(repo, flaky)
    assert isinstance(result, Assessment)
    assert result.summary == "0 of 1 direct dependencies more than a major version behind"


@pytest.mark.parametrize(
    "files",
    [{"pyproject.toml": "not toml ["}, {"Cargo.toml": "not toml ["},
     {"package.json": "not json"}, {"package.json": "[]"},
     {"pyproject.toml": '[project]\ndependencies = ["requests>=1"]\n', "uv.lock": "not toml ["}],
)  # fmt: skip
def test_unreadable_manifests_and_lockfiles_are_skipped(
    make_repo: MakeRepo, files: dict[str, str]
) -> None:
    dependencies = list(freshness.direct_dependencies(make_repo(files)))

    assert dependencies in ([], [freshness.Dependency("pypi", "requests", "1", "pyproject.toml")])


def test_lowest_allowed_version_and_the_line_that_names_it() -> None:
    assert freshness._lowest(">=1.2.3, <2") == "1.2.3"
    assert freshness._lowest("<2") is None
    assert freshness._lowest("") is None
    assert freshness._line_naming("x = 1\n", "requests") is None


@pytest.fixture
def deps_dev(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """deps.dev answers are cached in a fresh folder; returns the URLs asked for."""
    monkeypatch.setattr(freshness, "CACHE", tmp_path / "cache")
    asked: list[str] = []
    return asked


def serve(monkeypatch: pytest.MonkeyPatch, asked: list[str], answer: object) -> None:
    def urlopen(request: object, timeout: float) -> io.BytesIO:
        assert timeout == 10
        url = request.full_url  # type: ignore[attr-defined]
        asked.append(url)
        if isinstance(answer, Exception):
            raise answer
        return io.BytesIO(json.dumps(answer).encode())

    monkeypatch.setattr("urllib.request.urlopen", urlopen)


def test_the_latest_release_is_fetched_once_a_day(
    deps_dev: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    versions = {"versions": [{"versionKey": {"version": "1.0"}},
                             {"versionKey": {"version": "2.0"}, "isDefault": True}]}  # fmt: skip
    serve(monkeypatch, deps_dev, versions)

    assert FETCH("npm", "@types/node") == "2.0"
    assert FETCH("npm", "@types/node") == "2.0"
    assert deps_dev == ["https://api.deps.dev/v3/systems/npm/packages/%40types%2Fnode"]


@pytest.mark.parametrize(
    ("answer", "expected"),
    [({"versions": [{"versionKey": {"version": "1.0"}}]}, None), ({}, None),
     (urllib.error.HTTPError("u", 404, "Not Found", Message(), None), None)],
)  # fmt: skip
def test_a_package_without_a_default_release_has_no_latest(
    deps_dev: list[str], monkeypatch: pytest.MonkeyPatch, answer: object, expected: None
) -> None:
    serve(monkeypatch, deps_dev, answer)

    assert FETCH("pypi", "private") is expected


def test_a_server_error_is_raised(deps_dev: list[str], monkeypatch: pytest.MonkeyPatch) -> None:
    serve(monkeypatch, deps_dev, urllib.error.HTTPError("u", 500, "Oops", Message(), None))

    with pytest.raises(urllib.error.HTTPError):
        FETCH("pypi", "requests")
