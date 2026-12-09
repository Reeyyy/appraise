from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import pytest

from appraise import freshness, tools
from appraise.inventory import Repo, load_repo
from appraise.model import Assessment, Evidence, Finding, NotAssessed, Summary
from appraise.report import build_report
from appraise.rubric import load_rubric
from appraise.scoring import score


@pytest.fixture(autouse=True)
def no_downloads(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tests never download tools or ask deps.dev: each one that does fakes it."""

    def locate(tool: tools.Tool) -> Path:
        message = f"{tool.name} couldn't be downloaded (tests run offline)"
        raise tools.ToolMissingError(message)

    def offline(*_: object) -> None:
        raise OSError

    monkeypatch.setattr(tools, "locate", locate)
    monkeypatch.setattr(freshness, "fetch_latest", offline)


@pytest.fixture
def evidence() -> Evidence:
    """A small, realistic scanned repository."""
    summary = Summary(
        name="shop",
        commit="a" * 40,
        profile="web_service",
        language="Python",
        framework="FastAPI",
        lines=42_000,
        age_years=3.2,
        contributors=4,
        days_since_last_commit=2,
    )
    assessments = (
        Assessment(
            "security.secrets",
            "measured",
            "1 secret in current code",
            (
                Finding(
                    "security.secrets",
                    "AWS access key",
                    50,
                    "critical",
                    file="config/settings.py",
                    line=12,
                    effort="small",
                    cap="secret_in_code",
                ),
            ),
        ),
        Assessment("security.vulnerable_dependencies", "measured", "38 packages, none vulnerable"),
        Assessment(
            "maintainability.complexity",
            "measured",
            "2 of 120 functions are complex",
            (
                Finding(
                    "maintainability.complexity",
                    "checkout() has complexity 24",
                    8.3,
                    "low",
                    file="shop/cart.py",
                    line=40,
                ),
                Finding(
                    "maintainability.complexity",
                    "refund() has complexity 15",
                    8.3,
                    "low",
                    file="shop/payments.py",
                    line=7,
                ),
            ),
        ),
        Assessment("reliability.test_ratio", "measured", "31 test files for 60 source files"),
        Assessment(
            "fit_for_purpose.features_present",
            "judged",
            "5 of 6 claimed features found",
            (
                Finding(
                    "fit_for_purpose.features_present",
                    "No CSV export, claimed in README",
                    20,
                    "high",
                ),
            ),
        ),
        Assessment("modernity.runtime_support", "measured", "Python 3.12 supported until 2028-10"),
        Assessment("ai_readiness.documentation", "measured", "README and AGENTS.md present"),
    )
    waiting = ("waiting for an agent's judgement", "Run appraise questions")
    not_assessed = (
        NotAssessed("security.static_analysis", *waiting),
        NotAssessed("security.access_control", *waiting),
        NotAssessed("maintainability.duplication", "the duplication check failed"),
    )
    return Evidence(
        summary, assessments, not_assessed, ("gitleaks scanned the current files only",)
    )


def report_for(evidence: Evidence, wins: int = 3) -> dict[str, Any]:
    """The JSON report for this evidence, with its best ``wins`` quick wins."""
    rubric = load_rubric()
    profile = evidence.summary.profile
    scores = score(rubric, profile, evidence.assessments, evidence.not_assessed)
    return build_report(evidence, scores, rubric, wins)


@pytest.fixture
def report(evidence: Evidence) -> dict[str, Any]:
    """The report for the ``evidence`` fixture."""
    return report_for(evidence)


@pytest.fixture
def make_repo(tmp_path: Path) -> Callable[[Mapping[str, str]], Repo]:
    """Write files, given as path: text, and load them as a repository."""

    def make(files: Mapping[str, str]) -> Repo:
        for path, text in files.items():
            (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
            (tmp_path / path).write_text(text, encoding="utf-8")
        return load_repo(tmp_path)

    return make
