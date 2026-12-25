# Example investigations

Three saved runs of `newcomer investigate --fix` on public projects, with the local model `qwen3.5:9b` on a
MacBook with 18 GB. They were chosen to show a repair with evidence, one that needs a person, and one
that is wrong. They are not a measure of how often Newcomer succeeds: for that, see the
[evaluations](../investigate-evaluation.md).

| Example | What it is | Result of the tool | Is the patch right? |
|---|---|---|---|
| [humanize](humanize/report.txt) | **Development rerun**, not an independent success | `verified` | Yes: the tests of the historical fix pass too |
| [listmonk-mcp](listmonk-mcp/report.txt) | Evaluation run | `target_resolved`, needs review | Only with version 2 of `mcp` |
| [graphql-upload-minimal](graphql-upload-minimal/report.txt) | Evaluation run | `target_resolved`, needs review | **No**, it is incomplete |

`target_resolved` means that the failing command passes and nothing more. It is not a verified repair.

| | humanize | listmonk-mcp | graphql-upload-minimal |
|---|---|---|---|
| Original failure | `OverflowError` for a long negative time span | `cannot import name 'FastMCP'` | `ERR_PACKAGE_PATH_NOT_EXPORTED` |
| Reproduced after | 13 s | 30 s | 41 s |
| Cause confirmed by a change after | 107 s | 518 s | 163 s |
| Patch checked from scratch after | 148 s | 569 s | 285 s |
| Changes / observations | 2 / 0 | 2 / 2 | 1 / 0 |
| Model replies | 6 | 20 | 4 |
| Tokens in / out | 32,209 / 1,815 | 203,521 / 3,737 | 23,727 / 1,374 |
| Tests that passed before and still do | 744 | none could start before | can't be told: Mocha's tests weren't readable then |
| Check of the behavior given by the user | none | passes | passes, but covered only one file |

- **humanize.** The case failed in its evaluation, and again in a first rerun. Newcomer was improved with this case in view, and
  the second rerun succeeded. So it shows what a verified run looks like, and nothing about new projects.
- **listmonk-mcp.** `mcp` 2 renamed a class, and the patch uses the new name. See the
  [compatibility check](../evaluations/stage51-real/addendum-listmonk-mcp.md).
- **graphql-upload-minimal.** `package.json` shared a whole folder in a way that Node.js dropped. The patch lists only the one
  file that the failing command loads. The check given to Newcomer covered only that file as well, so nothing caught it.

## Files

Each folder has `report.txt` (what the terminal shows), `fix.patch`, and `trace.json` (everything: hypotheses, experiments, events
with their times, command output, checks and the outcome). `trace.json` has the format of
`--show ID --json` ([interfaces](../investigate-interfaces.md)), plus a key `demonstration` with the label.
`demos.json` says which saved runs these are. All of it is made by `tests/live/demo.py`.

The saved records are from stage 5.1. Names that changed since then are shown as they are today, so
`verified_without_regression_tests` appears as `target_resolved`. No result was changed. Secrets are redacted, and email
addresses and local paths are removed. The traces contain parts of the three projects, all under
the MIT license.
