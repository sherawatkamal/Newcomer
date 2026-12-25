# Evaluation of the Diagnostic Agent (stage 4)

One run per broken sample repo, on 2026-12-24, with `qwen3.5:9b` on a MacBook with 18 GB. The
code, prompt, settings and grading rules were fixed before the first run, and no run was repeated
or replaced. The prompt was developed on three other small projects. To run it again:
`uv run python -m tests.live.investigate FOLDER`.

The raw results and settings are in `evaluations/stage4-diagnosis/`. After the runs, only the
`--help` text changed in the source.

Settings: context 32768 tokens, seed 1, at most 6 rounds, 12 experiments, 30 replies and
30 minutes, two containers at once. The agent got the repo and the failing command, as a user would give them.

**4 of 6 diagnoses were correct, and the same 4 were confirmed by a change.** That is exactly the
minimum for going on. Six small repos, written by the author of the tool, say little about
real projects.

| Repo | Reproduced | Outcome | Correct | Confirmed by a change | Hypotheses | Experiments | Rounds | Refused calls | Tokens in / out | Seconds |
|---|---|---|---|---|---|---|---|---|---|---|
| guest-list | yes | `intervention_validated` | yes | yes | 3 | 3 | 2 | 0 | 20245 / 1305 | 78 |
| trail-log | yes | `intervention_validated` | yes | yes | 3 | 1 | 1 | 1 | 11631 / 734 | 44 |
| form-mailer | yes | `error` | no | no | 3 | 6 | 6 | 6 | 89674 / 6374 | 219 |
| rate-cache | yes | `intervention_validated` | yes | yes | 3 | 2 | 1 | 6 | 29966 / 2362 | 92 |
| split-bill | yes | `intervention_validated` | yes | yes | 3 | 1 | 1 | 2 | 22588 / 1391 | 61 |
| stock-sheet | yes | `error` | no | no | 3 | 6 | 6 | 4 | 88589 / 10602 | 323 |

"Correct" compares the accepted explanation with the rules in `tests/live/investigate.py`. It was
graded by the AI assistant that wrote the agent, who knew the answers. A second reader should check it.

## Why two failed

In both, the agent named the right cause but could not back it, so its claim was refused. That
counts as a failure.

- **form-mailer.** It tried to rewrite the code for another module and got the new
  code wrong four times. It never tried an older Python, although that was its second hypothesis. Then
  it tested its own new code with an observation, which failed and marked the right hypothesis as refuted.
- **stock-sheet.** Its edit removed the original error, but the new import needed one more
  change. It saw the information it needed, yet repeated the same edit. Its last reply
  hit the length limit.

Weaknesses that the six runs show:

1. One badly aimed observation refutes a hypothesis, although it may test something else.
2. A `different_failure` can be real progress, but the agent gets no credit for it.
3. When the rounds are used up and the claims are refused, the run ends as `error`. `budget_exhausted`
   would describe it better.
4. A duplicate experiment uses up a round.
5. An observation that fails can count as "came out as predicted": in guest-list, `python -c` failed, but
   Python's error repeated the source line, which contained the expected text. No outcome depended on it.

These were fixed after this evaluation, in a commit of its own, and tried on three new practice
projects. The results above stay as they are. Any later run on these six is a regression check, not
an independent evaluation.
