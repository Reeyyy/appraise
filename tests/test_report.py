import json
from importlib.resources import files
from typing import Any

from jsonschema import Draft202012Validator

from appraise.model import Evidence
from appraise.report import SCHEMA_VERSION, build_report
from appraise.rubric import load_rubric
from appraise.scoring import score

SCHEMA = json.loads(files("appraise").joinpath("report.schema.json").read_text(encoding="utf-8"))


def test_schema_is_itself_valid() -> None:
    Draft202012Validator.check_schema(SCHEMA)


def test_schema_and_code_agree_on_the_version() -> None:
    assert SCHEMA["properties"]["schema_version"]["const"] == SCHEMA_VERSION


def test_report_matches_the_schema(evidence: Evidence) -> None:
    rubric = load_rubric()
    scores = score(rubric, "web_service", evidence.assessments, evidence.not_assessed)
    report = build_report(evidence, scores, rubric)

    Draft202012Validator(SCHEMA).validate(json.loads(json.dumps(report)))


def test_report_carries_scores_findings_and_notes(evidence: Evidence) -> None:
    rubric = load_rubric()
    scores = score(rubric, "web_service", evidence.assessments, evidence.not_assessed)
    report = build_report(evidence, scores, rubric)

    security = report["dimensions"][0]
    assert security["cap"] == {
        "id": "secret_in_code",
        "description": "Secret committed in current code",
        "max": 30,
    }
    secrets = security["criteria"][0]
    assert secrets["source"] == "measured"
    assert secrets["findings"][0]["file"] == "config/settings.py"
    assert "criterion" not in secrets["findings"][0]
    assert secrets["findings"][0]["severity"] == "critical"
    unsafe = security["criteria"][2]
    assert unsafe["status"] == "not_assessed"
    assert unsafe["reason"] == {
        "text": "waiting for an agent's judgement",
        "fix": "Run appraise questions",
    }
    assert secrets["reason"] is None
    assert report["notes"] == ["gitleaks scanned the current files only"]


def test_report_describes_the_repository_and_its_best_quick_wins(report: dict[str, Any]) -> None:
    rubric = load_rubric()
    wins = report["quick_wins"]

    assert report["repository"]["description"].startswith("Python · FastAPI web service · ")
    assert [d["short"] for d in report["dimensions"]] == [d.short for d in rubric.dimensions]
    assert len(wins["fixes"]) == 3
    first = wins["fixes"][0]
    assert (first["criterion"], first["dimension"], first["file"]) == (
        "security.secrets",
        "security",
        "config/settings.py",
    )
    assert (first["before"], first["after"]) == (30, 100)
    assert wins["overall"] > report["overall"]["score"]
    assert wins["gain"] >= wins["overall"] - report["overall"]["score"] - 1
    assert report["overall"]["weakest"] == "security"
    complexity = report["dimensions"][1]["criteria"][0]
    assert (complexity["score"], complexity["band"]) == (83, "green")
    assert report["dimensions"][1]["criteria"][2]["band"] is None
