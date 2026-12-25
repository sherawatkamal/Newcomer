# Interfaces of `newcomer investigate`

For programs that start investigations or show them, such as the local dashboard. Everything here runs on the
user's computer. The dashboard (`newcomer serve`)
is such a program. Its own web API is described in [dashboard.md](dashboard.md), and can change at any time.

There are two ways in: the command, for any language, and Python functions. Both use the same database, so one program
can start an investigation while another reads it.

**What stays stable:** the names on this page. New fields, event types and result values may be added, so ignore what you don't
know. Renaming or removing something needs a new `schema_version`. Modules and functions that aren't named here can change at any time.

## The rule for results

Decide with `outcome.verified`, never with a hypothesis, an exit code or the presence of a patch.

| `outcome.result` | `verified` | `needs_review` | Exit code | What to show |
|---|---|---|---|---|
| `verified` | true | false | 0 | Repair verified |
| `target_resolved` | **false** | **true** | 3 | The failing command passes, but that nothing else broke was shown only in part, or not at all. Never show it as verified. |
| anything else | false | false | see below | No accepted repair |

`outcome.headline` and `outcome.reason` are ready to show. If `outcome.note` isn't empty, show it too: the record was judged by an
older rule. `verified` means that every test that passed before was compared by name. "Verified" covers only the commands that ran, with the versions
that were installed. The limits are part of the result, in `conclusion.limits` and each repair's `result.limits`.

Other values of `result`, by where the investigation ended:

- **Reproducing:** `reproduced` (1); `not_reproduced`, `different_failure`, `unstable`, `setup_failed`, `timed_out`, `inconclusive` (5);
  `blocked` (4); `error` (2); `cancelled` (130)
- **Diagnosing:** `intervention_validated`, `evidence_supported` (1); `inconclusive`, `budget_exhausted` (5); `blocked` (4);
  `error` (2); `cancelled` (130)
- **Repairing:** `not_repaired`, `budget_exhausted`, `rejected` (1); `inconclusive` (5); `error` (2); `cancelled` (130)
- **`unfinished`**, with `exit_code: null`: still running, or killed. The database can't tell which. The program that
  started it can.

The number in brackets is the exit code. A command line that can't be used ends with 2, before an investigation exists.

## Start

```
newcomer investigate PATH --command "..." --fix [--expect TEXT] [--setup CMD]... [--check CMD]... [--accept CMD]...
```

`--diagnose` stops after the diagnosis. Without either, it only reproduces the failure and uses no model. Progress goes to
stderr, and the report to stdout. One early line on stderr ends with the new id: `Investigation inv-...`. The command returns
only when the investigation has ended.

In Python, choose the id first, so that you can follow the events:

```python
from newcomer.investigate.reproduce import Request, reproduce
from newcomer.investigate.schemas import AgentBudget, ExperimentBudget, RepairBudget
from newcomer.investigate.store import EventStore, new_id
from newcomer.sandbox.types import SandboxLimits

name = new_id()
with EventStore() as store:                 # ~/.newcomer/investigations.db
    found = await reproduce(
        path, Request(command="pytest tests/test_x.py", expected_error="KeyError"), store,
        limits=SandboxLimits(), log=print, investigation_id=name,
        agent=provider,                     # leave out: only reproduce
        repair_budget=RepairBudget(),       # leave out: only diagnose
    )
```

- `provider` is a model provider (`newcomer.models`). Only models on this computer are supported.
- `UserError` means that the request can't be run, for example because the folder isn't a git repository. Its text is for the user.
- `path` and all commands come from the user. A dashboard must not take them from a web page of another origin:
  whoever can start an investigation can run commands in a container with internet access.
- Containers need a lot of memory. Run one investigation at a time: hold `only_one(database)` from `running.py` meanwhile, as the
  command and the dashboard do. It raises `BusyError` if another program holds it.

## Cancel

- **Command:** send SIGINT or SIGTERM to the process and wait for it to end. It removes its containers, saves what it has, and ends with
  130 or 143. A second signal doesn't make it faster.
- **Python:** cancel the asyncio task that awaits `reproduce()`, then await it. It raises `CancelledError` after the cleanup.

Nothing can cancel an investigation by its id, so keep the process or the task. After `kill -9`
the investigation stays `unfinished`, and the next run removes expired containers.

## History

`newcomer investigate --list --json`, or `history(store)` from `report.py`. Newest first:

```json
[{"id": "inv-...", "created_at": "...", "repo": "humanize", "command": "...", "result": "verified", "verified": true}]
```

It reads every saved investigation in full, so it gets slower as they add up.

## Events, in order

`store.events(id, after=0)` returns those with a higher `seq`. `seq` starts at 1 and has no gaps within one investigation. Events are saved at once and
never changed. To follow a run, ask again with the last `seq` that you have. There is no push.
A second process may read while the first writes: open its own `EventStore`, one per thread.

An event has `investigation_id`, `seq`, `at` (UTC), `type` and `data`. `data` depends on the type.

| Stage | Types, in their usual order |
|---|---|
| Start | `investigation_started`, `profile_recorded`, `contract_frozen` |
| Reproduce, twice at the same time | `run_started`, `environment_recorded`, `failure_fingerprinted`, `run_finished`, then `runs_compared` |
| Prepare | `agent_started`, `preparation_started`, `environment_prepared`, `control_started`, `control_finished` |
| Model at work | `model_requested`, `model_replied`, `file_inspected`, `files_searched`, `output_inspected`, `tool_call_refused` |
| Hypotheses | `hypothesis_proposed`, `hypothesis_status_updated`, `investigation_replanned`, `diagnosis_claimed` |
| Experiments, several at once | `experiment_scheduled`, `experiment_started`, `intervention_applied`, `observation_recorded`, `experiment_completed` |
| Diagnosis | `diagnosis_recorded` |
| Repair | `repair_started`, `repair_received`, `patch_created`, `policy_checked`, `repair_retried` |
| Verify from scratch | `baseline_started`, `baseline_recorded`, `verification_started`, `clean_environment_prepared`, `patch_applied`, `target_checked`, `acceptance_checked`, `regression_checked`, `verification_finished` |
| End | `repair_ended`, `finished` |
| In all stages | `command_started`, `command_finished` |

`model_retried` (`agent`, `turn`, `retry`, `most`, `reason`, `status`, `wait_seconds`) says that the model server failed and the request is sent
again after that wait. `model_failed` (`agent`, `turn`, `attempts`, `reason`, `transient`) says that it was given up. `model_replied` has the server's
own counts, `input_tokens` and `output_tokens`, and `estimated_tokens`, which we expected before.

Other types exist for rare cases, such as limits and cancelled experiments. `finished` is always the last one, unless
the process was killed. Events of parallel work are mixed: `data.run`, `data.experiment` and `data.repair` say what each belongs to.

The details of `data` can grow. Build a timeline from events, but take facts from the investigation below.
Events are translated as they are read if they use an old name (`verified_without_regression_tests`), so don't read the SQLite tables yourself.

## Details

`newcomer investigate --show ID --json`, or `read_investigation(store, id)` for the record and `to_json(store, record, patches_folder(store.path))`
for the same text. An unknown id is a `UserError`, and exit code 2.

| Key | Content |
|---|---|
| `schema_version` | 1 |
| `outcome` | `result`, `verified`, `needs_review`, `headline`, `reason`, `exit_code`, `candidate_id`, `note` |
| `investigation` | The record: `contract`, `runs`, `hypotheses`, `experiments`, `diagnosis`, `agent`, `baseline`, `repairs`, `repair_outcome`, `repairer`, `conclusion` and more (`Investigation` in `schemas.py`) |
| `events` | All events, as above |
| `patches` | Candidate id to patch text, **redacted** |
| `outputs` | Execution id to the saved output, redacted |

`Investigation.model_json_schema()` gives the full schema. Reading works while the investigation runs. Parts that don't exist yet are null or empty.
Everything in it can contain text from the tested project or the model. Treat it as untrusted: escape it, and never render it as HTML.

## Patches

The accepted one is `outcome.candidate_id`. Empty means that there is none. Rejected ones stay in `investigation.repairs`
with their verdicts.

- **To show:** `patches[candidate_id]` in the JSON.
- **To download or apply:** the file `patches_folder(database) / repair.patch.file` (`verify.py`), which is `patches/` next to the database.
  It is **not redacted**, because a changed patch doesn't apply. Only the user can read the file. `repair.patch` also has its hash.

Newcomer never applies a patch.

## Model usage

`investigation.agent` (diagnosis) and `investigation.repairer` (repair) have the same fields: `model`, `turns`, `retries`, `tool_calls`, `rounds`,
`interventions`, `observations`, `files_read`, `refused_calls`, `input_tokens`, `output_tokens`, `model_seconds`, `seconds`. Add both for the total.
A `repairer` with 0 turns means that the validated change became the patch without the model. Local models have no price, so there is no cost.

They are saved when each agent ends. Until then, `model_requested` events show that it is working.

### Regression evidence

Each repair's `result.suites` has one comparison for each command. Its `result` is `kept` (every test by name), `regressed`, `unclear`,
`nothing_to_keep`, or `unproven`: no regression was seen, but the tests couldn't be compared one by one. `unproven` is partial evidence. Show its
`reason` and the numbers in `before` and `after`. Its check in `result.checks` is `unavailable`, never `passed`.

## Changed in stage 5.3

Nothing was renamed or removed, and `schema_version` is still 1.

- `verified` now needs every test by name, whatever the runner. With `unittest`, or a command that has only an exit code, the best result
  is `target_resolved`. Comparisons that were `kept` for these are `unproven`. Saved records keep their result.
- New fields: `mode` in `investigation_started` (`reproduce`, `diagnose` or `repair`: what was asked for), `outcome.note`, `retries` in the model usage, `estimated_tokens` in `model_replied`. New events: `model_retried`, `model_failed`.
- Models that run in Ollama's cloud are refused with a `UserError` before anything is sent.

## Changed in stage 5.2

- The verdict `verified_without_regression_tests` is now `target_resolved`, in new and old records.
- New: `outcome` and `patches` in the JSON, `--list`, `history()`, `final_outcome()`, `EventStore.ids()` and `investigation_id`.
- New values: `unproven` for a comparison of tests, and `names_missing` for a test run whose tests couldn't be told apart.
