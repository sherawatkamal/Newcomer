# Five historical failures of public projects (stage 5.1)

One run per case on 2026-12-25, with `qwen3.5:9b` on a MacBook with 18 GB. The projects, commits,
commands, checks and budgets (`cases.json`), the grading rules (`grading.json`) and the source
(`frozen-source.sha256`) were fixed before the first run. No run was repeated or replaced, and no
budget was changed. Whether the failures can be reproduced was not tried beforehand. The agents never saw the grading
rules, the historical fixes or the projects' discussions.

| Case | Kind | Diagnosis | Result of the tool | Patch right? | Tokens in / out | Changes / observations | Time |
|---|---|---|---|---|---|---|---|
| listmonk-mcp | dependency, Python | validated | `target_resolved` | yes | 203,521 / 3,737 | 2 / 2 | 9 min 29 s |
| node-extract | dependency, Node.js | validated | `target_resolved` | yes | 18,496 / 828 | 1 / 0 | 2 min 43 s |
| graphql-upload-minimal | configuration, Node.js | validated | `target_resolved` | **no** | 23,727 / 1,374 | 1 / 0 | 4 min 45 s |
| mesa | application, Python | none | `budget_exhausted`, no patch | – | 256,428 / 4,571 | 2 / 2 | 4 min 51 s |
| grunt-check-outdated | application, Node.js | validated | `target_resolved` | yes | 29,531 / 1,164 | 1 / 0 | 1 min 54 s |

| Measure | Result |
|---|---|
| Failures reproduced | 5 of 5 |
| Diagnoses confirmed by a change | 4 of 5 |
| Failing command passes with an accepted patch | 4 of 5 |
| Patches that are right | 3 of 5 |
| Repairs verified with regression evidence | **0 of 5** |
| Accepted patches that are wrong | 1 of 4 |
| Patches rejected during the runs | 0 |
| Runs that used up a budget | 1 (tokens, mesa) |
| Changes / observations | 7 / 4 |
| Tokens in / out | 531,703 / 11,674 |
| Total time | 23 min 42 s |

"Right" means that the patch passes checks the agents never saw, and that a reading of it agrees with the
rule in `grading.json`. The AI assistant that wrote the tool chose the cases and graded them. The patches are in
`patches/`, so that a person can check them. Five cases say little about other projects.

## What happened

- **listmonk-mcp.** `mcp` 2 renamed `FastMCP`. The agent used the new name everywhere. Six tests that
  couldn't start before now pass. The patch doesn't raise the lowest allowed version of `mcp`, so an
  environment that still has version 1 would now fail. The project itself limited the version instead.
- **node-extract.** `debug` was missing from the dependencies. The patch is the obvious one.
- **graphql-upload-minimal.** `package.json` uses a form that Node.js no longer supports to share a whole folder.
  The agent added only the one file that the failing command loads. The other modules in the folder still can't be
  loaded. The checks given to the tool covered only that file too, so it accepted the patch, with its warning.
- **mesa.** The agent found the right place, but its first change led to another error. Then it read one
  file backwards in 18 steps of about 20 lines, until the tokens ran out.
- **grunt-check-outdated.** The missing setting is now handled, and all defaults are used.

## Why no repair is "verified"

- **node-extract, graphql-upload-minimal:** both use Mocha, and some of their tests already failed. Newcomer
  can't read Mocha's list of tests, so it can't tell which passed before. Their output shows the same tests
  passing with and without the patch. This is a gap in Newcomer.
- **listmonk-mcp:** no test could start before the repair, so there was nothing to keep.
- **grunt-check-outdated:** `npm test` stops at an unrelated step before any test. That is a weakness
  of the chosen check.

## The checks were checked

The historical fixes went through the same hidden checks. Four passed. That of listmonk-mcp was
refused before it ran, because that commit also changes test settings. So, after the runs, two things were added
for this case: a reference patch that only limits the version, and a check that starts the
server with a stand-in for Listmonk, lists the tools and calls one. Both the reference and the agent's patch pass.

The token limit is checked between requests, so mesa's last request went over it.

## Development runs, not counted above

| humanize | Result | Requests | Tokens in / out | Largest request |
|---|---|---|---|---|
| before this stage | not solved | 27 | 415,214 | 23,207 |
| rerun 1 | not solved, `budget_exhausted` | 27 | 244,748 / 6,636 | 11,921 |
| rerun 2, after more changes | `verified`, 744 tests still pass | 6 | 32,209 / 1,815 | 6,717 |

The full reports of both reruns are in `humanize-rerun-1.txt` and `humanize-rerun-2.txt`.

Tokens per request fell from 15,378 to 9,065 between the first two, which are the fair comparison: both have 27
requests. The third run needed fewer requests because it found the cause quickly. The model
answers differently each time, so one success doesn't show that the last changes caused it.

## Changed after the runs

Only how results are named and shown: a hypothesis whose patch reached `target_resolved` was labeled
`repair verified`, and is now labeled `target resolved`. The label of the checks was corrected too.
Decisions, prompts and tools are as evaluated. `demo-listmonk-mcp/trace.json` is the saved record, so it
still has the old name in one event.
