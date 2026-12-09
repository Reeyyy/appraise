"""Questions only judgement can answer, and the checks that keep the answers honest.

Appraise never calls a model. ``appraise questions`` prints the questions; the
agent running Appraise answers them in ``.appraise/answers.json``; this module
checks every answer before it can affect a score. An answer is only used for
the commit it was made for, and every finding must cite a real file and line.
"""

import json
from collections.abc import Collection, Iterable, Mapping, Set
from typing import Any, get_args

from appraise.inventory import Repo
from appraise.model import Assessment, Effort, Finding, NotAssessed, Severity
from appraise.rubric import Rubric

ANSWERS = ".appraise/answers.json"
WAITING = "waiting for an agent's judgement"
ASK = "Run appraise questions"

QUESTIONS: Mapping[str, str] = {
    "security.static_analysis": (
        "Is any code unsafe whatever its input: weak cryptography, disabled certificate checks, "
        "eval, or unsafe deserialisation?"
    ),
    "security.access_control": (
        "Is every route or action that reveals or changes private data protected by "
        "authentication and authorisation checks?"
    ),
    "security.injection": (
        "Does untrusted input reach SQL, shell commands, file paths, HTML or templates "
        "without parameters or escaping?"
    ),
    "security.configuration": (
        "Are the defaults safe: debug off in production, strict CORS, secure cookies, "
        "and no credentials in default config?"
    ),
    "maintainability.dead_code": (
        "Is there code that is never called, commented-out code, or features behind flags "
        "that are always off?"
    ),
    "maintainability.coupling": (
        "Do modules depend on each other in cycles, or reach into each other's internals "
        "instead of using clear interfaces?"
    ),
    "reliability.test_quality": (
        "Do the tests check real behaviour with meaningful assertions, rather than mocking "
        "everything or asserting nothing?"
    ),
    "reliability.error_handling": (
        "Are errors handled where they can be, and never silently swallowed by an empty "
        "catch, a bare except or an ignored error value?"
    ),
    "fit_for_purpose.features_present": (
        "Does every feature the README and docs claim exist in the code? List the claims, "
        "then find each one. With no README, infer the purpose from the code and say so."
    ),
    "fit_for_purpose.features_tested": "Is each main feature covered by at least one test?",
    "fit_for_purpose.no_unrequested_features": (
        "Is there functionality the stated purpose doesn't need: commands, options, output "
        "formats or integrations nobody asked for? Cite where each one lives."
    ),
    "fit_for_purpose.setup_documented": (
        "Could a newcomer install, configure and run it from the documentation alone?"
    ),
    "modernity.dependency_freshness": (
        "Is every direct dependency within one major version of its latest release?"
    ),
    "modernity.deprecated_apis": (
        "Does the code use deprecated APIs, language features or patterns that have "
        "modern replacements?"
    ),
    "ai_readiness.type_coverage": (
        "Are functions and data typed, with type hints, TypeScript or a typed language, "
        "so tools can check them?"
    ),
    "ai_readiness.conventions": (
        "Are naming, layout and error handling consistent, and is the style enforced by a "
        "linter or formatter?"
    ),
    "ai_readiness.test_speed": (
        "Can the tests run quickly and without external services, so an agent can run "
        "them after every change?"
    ),
}

INSTRUCTIONS = """\
Appraise needs your judgement on {count} questions about {name}.

Look through the code for each question, then write what you find to
{answers} in this shape:

{{
  "commit": {commit},
  "answers": [
    {{
      "criterion": "security.access_control",
      "summary": "One line on what you checked and what you found",
      "findings": [
        {{"message": "Deleting an order needs no login", "severity": "high",
         "file": "src/routes/orders.py", "line": 42, "effort": "small"}}
      ]
    }}
  ]
}}

Rules:
- Cite the file and line for every finding. Findings without a real citation are discarded.
- Severity: critical (exploitable or losing data now), high, medium or low.
- Effort to fix: small (under an hour), medium (about a day) or large (more).
- Finding nothing is a valid answer: give a summary and an empty findings list.
- Judge only what the code shows. Leave out any question you cannot answer.

Then run appraise again to see the scores.

Questions:
"""


def questions(
    rubric: Rubric, profile_id: str, measured: Collection[str] = ()
) -> list[tuple[str, str, str]]:
    """The criterion, its name and its question, for each judged criterion that applies.

    A criterion Appraise measured needs no judgement, so it isn't asked.
    """
    skipped = {*rubric.profiles[profile_id].not_applicable, *measured}
    return [
        (reference, criterion.name, QUESTIONS[reference])
        for dimension in rubric.dimensions
        for criterion in dimension.criteria
        if (reference := f"{dimension.id}.{criterion.id}") in QUESTIONS and reference not in skipped
    ]


def render_questions(
    repo: Repo,
    rubric: Rubric,
    profile_id: str,
    commit: str | None,
    measured: Collection[str] = (),
) -> str:
    """The questions as instructions an agent can follow."""
    asked = questions(rubric, profile_id, measured)
    text = INSTRUCTIONS.format(
        count=len(asked), name=repo.root.name, answers=ANSWERS, commit=json.dumps(commit)
    )
    return text + "\n".join(
        f"\n{reference}  ({name})\n  {question}" for reference, name, question in asked
    )


def prepare(repo: Repo) -> None:
    """Make the folder the answers go in, kept out of git.

    A scanned repository is untrusted, so a link here is refused rather than
    followed: writing through it could overwrite a file anywhere.
    """
    folder = (repo.root / ANSWERS).parent
    ignore = folder / ".gitignore"
    for path in (folder, ignore):
        if path.is_symlink():
            message = f"{path.relative_to(repo.root).as_posix()} is a link; remove it and retry"
            raise ValueError(message)
    if folder.exists() and not folder.is_dir():
        message = f"{folder.name} is a file, where the answers folder goes; remove it and retry"
        raise ValueError(message)
    folder.mkdir(exist_ok=True)
    ignore.write_text("*\n", encoding="utf-8")


def load_answers(
    repo: Repo, rubric: Rubric, commit: str | None, allowed: set[str]
) -> tuple[list[Assessment], list[str]]:
    """The judged assessments that pass every check, and notes on what was left out."""
    path = repo.root / ANSWERS
    if not path.exists():
        return [], []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError:
        return [], [f"{ANSWERS} can't be read, so it was ignored"]
    except ValueError:
        return [], [f"{ANSWERS} is not valid JSON, so it was ignored"]
    if not isinstance(data, dict) or not isinstance(data.get("answers"), list):
        return [], [f"{ANSWERS} has no answers list, so it was ignored"]
    if data.get("commit") != commit:
        return [], [f"{ANSWERS} was written for another commit; run appraise questions again"]

    lines = {file.path: file.lines for file in repo.files}
    assessments: dict[str, Assessment] = {}
    for answer in data["answers"]:
        assessment = _assessment(rubric, answer, allowed - assessments.keys(), lines)
        if assessment:
            assessments[assessment.criterion] = assessment
    discarded = len(data["answers"]) - len(assessments)
    notes = [f"Answers that failed validation were discarded: {discarded}"] if discarded else []
    if commit is None and assessments:
        notes.append(
            f"Outside git, {ANSWERS} can't be tied to the code it judged; renew it after changes"
        )
    return list(assessments.values()), notes


def unanswered(asked: Iterable[str], answered: Iterable[Assessment]) -> list[NotAssessed]:
    """Each asked criterion without a valid answer, waiting for an agent."""
    done = {assessment.criterion for assessment in answered}
    return [NotAssessed(criterion, WAITING, ASK) for criterion in asked if criterion not in done]


def _assessment(
    rubric: Rubric, answer: Any, allowed: Set[str], lines: Mapping[str, int]
) -> Assessment | None:
    """An answer to a question still open, or None unless every part of it is valid."""
    if not isinstance(answer, dict):
        return None
    criterion, items = answer.get("criterion"), answer.get("findings")
    if not isinstance(criterion, str) or criterion not in allowed or not isinstance(items, list):
        return None
    findings = [finding for item in items if (finding := _finding(rubric, criterion, item, lines))]
    if len(findings) < len(items):  # one bad citation and the whole answer is suspect
        return None
    summary = str(answer.get("summary") or "Judged")
    return Assessment(criterion, "judged", summary, tuple(findings))


def _finding(rubric: Rubric, criterion: str, item: Any, lines: Mapping[str, int]) -> Finding | None:
    """A finding from an answer, or None unless it is complete and cites a real line."""
    if not isinstance(item, dict):
        return None
    message: Any = item.get("message")
    severity: Any = item.get("severity")
    file: Any = item.get("file")
    line: Any = item.get("line")
    effort: Any = item.get("effort", "medium")
    if isinstance(file, str):
        file = file.replace("\\", "/").removeprefix("./")
    valid = (
        all(isinstance(text, str) for text in (message, severity, effort, file))
        and message.strip()
        and severity in get_args(Severity)
        and effort in get_args(Effort)
        and file in lines
        and isinstance(line, int)
        and not isinstance(line, bool)
        and 1 <= line <= lines[file]
    )
    if not valid:
        return None
    penalty = rubric.severity_penalty(severity)
    return penalty.finding(criterion, message.strip(), file=file, line=line, effort=effort)
