# Three more historical failures of public projects (stage 5.2)

**0 of 3 were repaired.** All three failures were reproduced, but no run reached a diagnosis that an experiment
confirmed, so no patch was made. Nothing was wrongly accepted either.

One run per case on 2026-12-25, with `qwen3.5:9b` on a MacBook with 18 GB. The cases, commands, checks and budgets
(`cases.json`), the grading rules (`grading.json`) and the source (`frozen-source.sha256`) were fixed before the
first run, and the source was unchanged after the last. No run was repeated or replaced. The budgets are those of stage 5.1.

Before freezing, the cases were tried without a model: the failure had to reproduce and the historical fix had to be
`verified`. So "3 of 3 reproduced" is not a finding, and these runs show that a verified repair was possible in each case.

| Case | Kind | Diagnosis | How it ended | Tokens in / out | Changes / observations | Time |
|---|---|---|---|---|---|---|
| sinon | application, Node.js, Mocha | none | `budget_exhausted`: "conversation no longer fits" | 220,867 / 13,038 | 2 / 3 | 11 min 48 s |
| pyparsing | dependency, Python | none | `budget_exhausted`: tokens | 248,229 / 4,828 | 0 / 1 | 6 min 27 s |
| tablib | application, Python | none | `error`: the model server failed | 31,264 / 1,480 | 0 / 2 | 2 min 23 s |

| Measure | Result |
|---|---|
| Diagnoses confirmed by a change | 0 of 3 |
| Patches proposed / accepted / wrongly accepted | 0 / 0 / 0 |
| Repairs verified with regression evidence | **0 of 3** |
| Changes / observations | 2 / 6 |
| Tokens in / out | 500,360 / 19,346 |
| Total time | 20 min 38 s |

## What happened

- **sinon.** The failure comes from a plain object used as a table: it already "has" a `toString`. The agent looked mostly
  at another file. Both changes it tried left the failure. One reply used all 6,000 tokens it may have without calling a tool.
  Then the run was stopped because the conversation was thought to be full. **That was wrong, and is a bug in Newcomer:** the last request had
  11,815 of 32,768 tokens. The estimate includes the model's earlier reasoning, which the server leaves out. It is only used after old
  replies were shortened. It changed little here: about 16,000 tokens of the budget were left, enough for one more request.
- **pyparsing.** The first hypothesis named the right cause: `head` is passed on to a class that doesn't accept it. But the agent read
  almost all of one file before it had a hypothesis (reply 19 of 26). Its three attempts at a change were refused: the text to replace
  was a line of spaces, and then text that isn't in the file. The tokens ran out.
- **tablib.** The first hypothesis named the right cause: a column that has only empty cells gets the width 0. An observation confirmed the value.
  Then Ollama answered with an error 500, because it couldn't read the model's tool call. **Newcomer gives up on the
  first such error**, although the request could be sent again. It correctly blamed the model server and not the project.

## What this says about stage 5.2

- **Reading.** The small steps are gone: no run read a file backwards or paged through a lock file. But pyparsing shows that reading
  a large file in large parts can use up the tokens too. The limit of six parts in a row didn't help, because a search resets it.
- **Mocha.** No run got as far as comparing tests. With the historical fix and without a model, sinon's 1,600 Mocha tests were
  compared by name, and the result was `verified`.
- **Stages 5.1 and 5.2 together:** 3 right patches in 8 public projects, one wrong patch accepted as `target_resolved`, none `verified`.
  Eight cases, chosen and graded by the AI assistant that wrote the tool, say little about other projects.

## Not fixed, on purpose

The code in this commit is the code that was evaluated. Both bugs above are older than this stage, small, and don't need a
change of the prompts. They wait for a decision. Fixing them would not change these results.

## Development runs, not counted

Two old cases of stage 5.1 were run once each with the new reading rules, before freezing. They had been studied while the rules
were written, so they are not independent.

| Case | Stage 5.1 | Development run |
|---|---|---|
| mesa | no patch, 256,428 tokens read | `verified`, 72,307 |
| listmonk-mcp | `target_resolved`, 203,521 | `target_resolved`, 173,186 with the repair; limits `mcp` to version 1, as the project did |

The full reports of the three evaluated runs are in `reports/`, and the numbers of all runs in `results.jsonl` and
`development-runs.jsonl`.
