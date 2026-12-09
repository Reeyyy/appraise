---
name: appraise
description: Score a codebase from 0 to 100 on security, maintainability, reliability, fit for purpose, modernity and AI readiness, then explain the weakest areas and the quickest fixes. Use when the user asks to appraise, score, grade, audit or health-check a repository, or asks how good, healthy or maintainable a codebase is.
---

# Appraise

Appraise measures what it can and asks you to judge only the rest. You answer
fixed questions with cited findings; Appraise checks every citation and does all
the scoring, so the numbers never depend on your opinion of them.

## Steps

1. Get the questions for the repository (default: the current folder):

   ```
   appraise questions [PATH]
   ```

2. For each question, look through the code and decide what it shows. Write
   your answers to `.appraise/answers.json` in the repository, in exactly the
   shape the command prints, with the commit it prints. Rules that matter:
   - Every finding cites a real `file` and `line`; findings that don't are discarded.
   - Severity is `critical`, `high`, `medium` or `low`; effort is `small`, `medium` or `large`.
   - No problems found is a valid answer: a summary and an empty findings list.
   - Leave out a question you cannot answer from the code. Never guess.

3. Score it:

   ```
   appraise [PATH]
   ```

   If a note says answers were discarded, a citation or field was wrong. Fix the
   answer and score again: one bad finding discards its whole answer.

4. Show the output to the user exactly as printed, in a code block. Then, in two
   or three short sentences, name the weakest dimension and why.

5. Offer the next step:
   - `appraise details DIMENSION` lists every criterion and finding in one dimension.
   - `appraise quick-wins` ranks fixes by points gained for the effort.

## Notes

- If `appraise` is not installed: `uv tool install git+https://github.com/Reeyyy/appraise`.
- If a note says a criterion was not assessed, pass its reason and fix on to the
  user. Offline, for example, the scanners can't be downloaded on first use and
  Security is only partly assessed. In `appraise --json` each such criterion has
  a `reason`.
- `appraise --run-tests` also runs the repository's tests to time them. It runs
  the repository's code, so only add it when the user asks or agrees.
- `appraise --json` holds everything the scan prints, including
  `repository.description` and `quick_wins` (the top fixes and the overall
  score once they are fixed), if you need to quote or compare numbers.
- To compare several repositories: `appraise PATH1 PATH2 ...`, or `appraise all`
  for every repository in a folder.
- Answers are tied to a commit. After new commits, run `appraise questions` again.
