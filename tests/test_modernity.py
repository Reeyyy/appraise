import io
import json
import os
import time
from collections.abc import Callable, Mapping
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from appraise import modernity
from appraise.inventory import Repo
from appraise.model import Assessment, NotAssessed
from appraise.modernity import Releases, Runtime
from appraise.rubric import load_rubric

type MakeRepo = Callable[[Mapping[str, str]], Repo]

RUBRIC = load_rubric()
TODAY = date(2026, 12, 8)
PYTHON = [
    {"name": "3.15", "isEol": False, "eolFrom": "2031-10-31"},
    {"name": "3.10", "isEol": False, "eolFrom": "2027-03-31"},
    {"name": "3.8", "isEol": True, "eolFrom": "2024-10-07"},
]
NODE = [{"name": "24", "isEol": False, "eolFrom": None}]


def fetch(product: str) -> Releases:
    return {"python": PYTHON, "nodejs": NODE}[product]


def test_detects_one_runtime_per_product_nearest_the_root(make_repo: MakeRepo) -> None:
    repo = make_repo(
        {
            "pyproject.toml": '[project]\nrequires-python = ">=3.12"\n',
            ".python-version": "3.15\n",
            "web/.nvmrc": "v24.1.0\n",
            "package.json": '{"engines": {"node": ">=22"}}',
            "tools/go.mod": "module x\n\ngo 1.24\n",
        }
    )

    assert modernity.detect_runtimes(repo) == [
        Runtime("python", "Python", "3.15", ".python-version"),
        Runtime("nodejs", "Node.js", "24", "web/.nvmrc"),
        Runtime("go", "Go", "1.24", "tools/go.mod", minimum=True),
    ]


@pytest.mark.parametrize(
    ("version", "penalty", "cap", "summary"),
    [
        ("3.15", None, None, "Python 3.15 supported until 2031-10-31"),
        ("3.10", 30, None, "Python 3.10 supported until 2027-03-31"),
        ("3.8", 100, "runtime_end_of_life", "Python 3.8 past end of life"),
    ],
)
def test_runtime_support(
    make_repo: MakeRepo, version: str, penalty: int | None, cap: str | None, summary: str
) -> None:
    repo = make_repo({".python-version": f"{version}\n", ".nvmrc": "24\n"})

    assessment = modernity.check_runtimes(repo, RUBRIC, TODAY, fetch)

    assert isinstance(assessment, Assessment)
    assert assessment.summary == f"{summary}; Node.js 24 supported"
    assert [(f.penalty, f.cap) for f in assessment.findings] == (
        [(penalty, cap)] if penalty else []
    )


def test_a_runtime_that_cannot_be_checked_is_named_in_the_summary(make_repo: MakeRepo) -> None:
    repo = make_repo({".python-version": "3.99\n", ".nvmrc": "24\n"})

    assessment = modernity.check_runtimes(repo, RUBRIC, TODAY, fetch)

    assert isinstance(assessment, Assessment)
    assert assessment.summary == "Node.js 24 supported; endoflife.date doesn't list Python 3.99"


def test_no_runtime_checked_says_why(make_repo: MakeRepo) -> None:
    def offline(product: str) -> Releases:
        raise OSError(product)

    repo = make_repo({".python-version": "3.99\n", ".nvmrc": "24\n"})
    criterion = "modernity.runtime_support"

    assert modernity.check_runtimes(repo, RUBRIC, TODAY, offline) == NotAssessed(
        criterion,
        "couldn't reach endoflife.date to check Python 3.99; "
        "couldn't reach endoflife.date to check Node.js 24",
        "Check the connection to endoflife.date and scan again",
    )
    assert modernity.check_runtimes(repo, RUBRIC, TODAY, lambda _: PYTHON[:1]) == NotAssessed(
        criterion, "endoflife.date doesn't list Python 3.99; endoflife.date doesn't list Node.js 24"
    )


def test_no_runtime_named_is_nothing_to_assess(make_repo: MakeRepo) -> None:
    assert modernity.check_runtimes(make_repo({"app.py": "x\n"}), RUBRIC, TODAY, fetch) is None


def test_fetch_uses_a_fresh_cache_and_refreshes_a_stale_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(modernity, "CACHE", tmp_path)
    calls: list[str] = []

    def urlopen(request: Any, **_: object) -> io.BytesIO:
        calls.append(request.full_url)
        return io.BytesIO(json.dumps({"result": {"releases": NODE}}).encode())

    monkeypatch.setattr("urllib.request.urlopen", urlopen)

    assert modernity.fetch_releases("nodejs") == NODE
    assert modernity.fetch_releases("nodejs") == NODE
    assert calls == ["https://endoflife.date/api/v1/products/nodejs"]

    stale = time.time() - modernity.CACHE_SECONDS - 1
    os.utime(tmp_path / "nodejs.json", (stale, stale))
    modernity.fetch_releases("nodejs")
    assert len(calls) == 2


def test_an_unwritable_cache_is_not_an_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    blocker = tmp_path / "file"
    blocker.write_text("", encoding="utf-8")
    monkeypatch.setattr(modernity, "CACHE", blocker / "endoflife")
    body = json.dumps({"result": {"releases": NODE}}).encode()
    monkeypatch.setattr("urllib.request.urlopen", lambda *_, **__: io.BytesIO(body))

    assert modernity.fetch_releases("nodejs") == NODE


@pytest.mark.parametrize(
    ("version", "penalty", "message", "summary"),
    [
        ("3.15", None, None, "Python 3.15+ supported (3.15 until 2031-10-31)"),
        ("3.10", None, None, "Python 3.10+ supported (3.10 until 2027-03-31)"),
        (
            "3.8",
            30,
            "Python 3.8 reached end of life on 2024-10-07 but is still supported; "
            "raise the minimum version",
            "Python 3.8+ includes a version past end of life",
        ),
    ],
)
def test_a_minimum_version_is_not_the_version_in_use(
    make_repo: MakeRepo, version: str, penalty: int | None, message: str | None, summary: str
) -> None:
    repo = make_repo({"pyproject.toml": f'[project]\nrequires-python = ">={version}"\n'})

    assessment = modernity.check_runtimes(repo, RUBRIC, TODAY, fetch)

    assert isinstance(assessment, Assessment)
    assert assessment.summary == summary
    assert [(f.penalty, f.cap, f.message) for f in assessment.findings] == (
        [(penalty, None, message)] if penalty else []
    )


def test_an_end_of_life_without_a_date_says_so(make_repo: MakeRepo) -> None:
    repo = make_repo({".python-version": "2.7\n"})

    def undated(_: str) -> Releases:
        return [{"name": "2.7", "isEol": True, "eolFrom": None}]

    assessment = modernity.check_runtimes(repo, RUBRIC, TODAY, undated)

    assert isinstance(assessment, Assessment)
    assert assessment.findings[0].message == "Python 2.7 reached end of life; upgrade it"


def test_the_root_outranks_examples_however_they_sort(make_repo: MakeRepo) -> None:
    repo = make_repo(
        {
            "pyproject.toml": '[project]\nrequires-python = "<4,>=3.12"\n',
            "examples/old/pyproject.toml": '[project]\nrequires-python = ">=3.6"\n',
        }
    )

    (runtime,) = modernity.detect_runtimes(repo)

    assert (runtime.cycle, runtime.file) == ("3.12", "pyproject.toml")


def test_an_unexpected_answer_from_endoflife_date_is_a_reason(make_repo: MakeRepo) -> None:
    repo = make_repo({".python-version": "3.15\n"})

    def garbled(_: str) -> Releases:
        return [{"name": "3.15", "eolFrom": "soon"}]

    assert modernity.check_runtimes(repo, RUBRIC, TODAY, garbled) == NotAssessed(
        "modernity.runtime_support", "endoflife.date sent an unexpected answer for Python 3.15"
    )


def test_an_old_cache_is_used_when_offline(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(modernity, "CACHE", tmp_path)
    (tmp_path / "nodejs.json").write_text(json.dumps(NODE), encoding="utf-8")
    stale = time.time() - modernity.CACHE_SECONDS - 1
    os.utime(tmp_path / "nodejs.json", (stale, stale))

    def offline(*_: object, **__: object) -> io.BytesIO:
        raise OSError("offline")

    monkeypatch.setattr("urllib.request.urlopen", offline)

    assert modernity.fetch_releases("nodejs") == NODE
    with pytest.raises(OSError, match="offline"):
        modernity.fetch_releases("python")
