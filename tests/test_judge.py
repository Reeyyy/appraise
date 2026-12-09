import json
from collections.abc import Callable, Mapping

import pytest

from appraise import judge
from appraise.inventory import Repo
from appraise.model import Assessment, NotAssessed
from appraise.rubric import load_rubric

type MakeRepo = Callable[[Mapping[str, str]], Repo]

RUBRIC = load_rubric()
COMMIT = "c" * 40
ALLOWED = {"security.injection", "reliability.error_handling"}


def answers(*items: object, commit: str | None = COMMIT) -> str:
    return json.dumps({"commit": commit, "answers": list(items)})


def finding(**changes: object) -> dict[str, object]:
    return {"message": "Query built from input", "severity": "high", "file": "db.py", "line": 2,
            "effort": "small"} | changes  # fmt: skip


def test_every_question_is_a_real_criterion() -> None:
    rubric = load_rubric()
    criteria = {f"{d.id}.{c.id}" for d in rubric.dimensions for c in d.criteria}

    assert set(judge.QUESTIONS) <= criteria


def test_questions_skip_criteria_the_profile_does_not_use() -> None:
    rubric = load_rubric()

    general = [reference for reference, _, _ in judge.questions(rubric, "general")]
    library = [reference for reference, _, _ in judge.questions(rubric, "library")]

    assert "security.access_control" in general
    assert "security.access_control" not in library
    assert len(general) == len(judge.QUESTIONS)


def test_rendered_questions_tell_the_agent_what_to_write(make_repo: MakeRepo) -> None:
    text = judge.render_questions(make_repo({}), load_rubric(), "general", COMMIT)

    assert text.startswith(f"Appraise needs your judgement on {len(judge.QUESTIONS)} questions")
    assert f'"commit": "{COMMIT}"' in text
    assert "\nsecurity.injection  (Injection)\n  Does untrusted input" in text
    template = text[text.index("{") : text.index("Rules:")].strip()
    assert json.loads(template)["answers"][0]["findings"][0]["severity"] == "high"


def test_valid_answers_become_judged_assessments(make_repo: MakeRepo) -> None:
    repo = make_repo(
        {
            "db.py": "import sqlite3\nrun(query + name)\n",
            judge.ANSWERS: answers(
                {"criterion": "security.injection", "summary": "1 query", "findings": [finding()]},
                {"criterion": "reliability.error_handling", "findings": []},
            ),
        }
    )

    assessments, notes = judge.load_answers(repo, RUBRIC, COMMIT, ALLOWED)

    injection, errors = assessments
    assert (injection.source, injection.summary) == ("judged", "1 query")
    (only,) = injection.findings
    assert (only.penalty, only.severity, only.file, only.line, only.effort) == (
        20,
        "high",
        "db.py",
        2,
        "small",
    )
    assert (errors.summary, errors.findings) == ("Judged", ())
    assert notes == []


@pytest.mark.parametrize(
    "bad",
    [
        finding(line=3),
        finding(line=0),
        finding(line=True),
        finding(file="missing.py"),
        finding(severity="severe"),
        finding(effort="huge"),
        finding(message=" "),
        finding(severity=["high"]),
        finding(file={"db.py": 1}),
        "not a finding",
    ],
)
def test_findings_without_a_real_citation_are_discarded(make_repo: MakeRepo, bad: object) -> None:
    repo = make_repo(
        {
            "db.py": "a\nb\n",
            judge.ANSWERS: answers({"criterion": "security.injection", "findings": [bad]}),
        }
    )

    assessments, notes = judge.load_answers(repo, RUBRIC, COMMIT, ALLOWED)

    assert assessments == []
    assert notes == ["Answers that failed validation were discarded: 1"]


@pytest.mark.parametrize("file", ["./db.py", ".\\db.py"])
def test_citations_may_use_either_slash(make_repo: MakeRepo, file: str) -> None:
    repo = make_repo(
        {
            "db.py": "a\nb\n",
            judge.ANSWERS: answers(
                {"criterion": "security.injection", "findings": [finding(file=file)]}
            ),
        }
    )

    (assessment,), _ = judge.load_answers(repo, RUBRIC, COMMIT, ALLOWED)

    assert assessment.findings[0].file == "db.py"


def test_answers_outside_git_are_used_with_a_warning(make_repo: MakeRepo) -> None:
    repo = make_repo(
        {judge.ANSWERS: answers({"criterion": "security.injection", "findings": []}, commit=None)}
    )

    assessments, notes = judge.load_answers(repo, RUBRIC, None, ALLOWED)

    assert len(assessments) == 1
    assert notes == [
        f"Outside git, {judge.ANSWERS} can't be tied to the code it judged; renew it after changes"
    ]


def test_unknown_duplicate_and_malformed_answers_are_discarded(make_repo: MakeRepo) -> None:
    repo = make_repo(
        {
            judge.ANSWERS: answers(
                {"criterion": "security.injection", "findings": []},
                {"criterion": "reliability.error_handling", "findings": "none"},
                {"criterion": "reliability.error_handling"},
                {"criterion": "security.injection", "findings": []},
                {"criterion": "made.up"},
                {"criterion": ["security.injection"]},
                "text",
            )
        }
    )

    assessments, notes = judge.load_answers(repo, RUBRIC, COMMIT, ALLOWED)

    assert [a.criterion for a in assessments] == ["security.injection"]
    assert notes == ["Answers that failed validation were discarded: 6"]


@pytest.mark.parametrize(
    ("text", "note"),
    [
        ("{", "is not valid JSON, so it was ignored"),
        ("[]", "has no answers list, so it was ignored"),
        (answers(commit="old"), "was written for another commit; run appraise questions again"),
    ],
)
def test_unusable_answer_files_are_ignored(make_repo: MakeRepo, text: str, note: str) -> None:
    repo = make_repo({judge.ANSWERS: text})

    assert judge.load_answers(repo, RUBRIC, COMMIT, ALLOWED) == ([], [f"{judge.ANSWERS} {note}"])


def test_an_unreadable_answers_file_is_ignored(make_repo: MakeRepo) -> None:
    repo = make_repo({f"{judge.ANSWERS}/inside.txt": "a folder, not a file"})

    assert judge.load_answers(repo, RUBRIC, COMMIT, ALLOWED) == (
        [],
        [f"{judge.ANSWERS} can't be read, so it was ignored"],
    )


def test_unanswered_questions_wait_for_an_agent() -> None:
    answered = Assessment("security.injection", "judged", "Fine")

    (waiting,) = judge.unanswered(["security.injection", "reliability.error_handling"], [answered])

    assert waiting == NotAssessed("reliability.error_handling", judge.WAITING, judge.ASK)


def test_no_answers_yet(make_repo: MakeRepo) -> None:
    assert judge.load_answers(make_repo({}), RUBRIC, COMMIT, ALLOWED) == ([], [])
