# Plan: `newcomer investigate`

Given a local Git repository and a failing command, Newcomer reproduces the
failure in a container, tests competing explanations in separate containers,
proposes a small patch, and checks that patch from scratch. It returns the patch,
an evidence report and a trace.

This is a second mode. README testing (`newcomer <path>`) keeps working as it does.

**Status:** Stages 0, 1 and 2 are done.

## Decisions

- **The model proposes, code decides.** The model writes hypotheses, experiments
  and edits. Our own code judges results, enforces the policy and verifies.
- **Own asyncio code, not LangGraph.** The workflow is one loop with one two-way
  split. LangGraph's checkpoints can't restore a live container.
- **`packaging`** reads Python version and dependency rules, instead of a parser of ours.
- **Pydantic** for this mode's records only: one definition gives the model's tool
  schema, validation and saved JSON.
- **SQLite** through Python's own `sqlite3`: one ordered table of events, and one of outputs.
- **FastAPI with server-sent events** as an optional extra, read-only, on
  `127.0.0.1` only. **React and TypeScript** for the page, built last.
- **Local Ollama, `qwen3.5:9b`.** One model request at a time.
- **Two containers at a time**, or one if the repo needs more memory. Docker's own
  memory setting is not changed.
- **No** automatic patch application, paid APIs, MCP or RAG.

## Reproduction contract

An immutable `ReproductionSpec`, fixed before the first hypothesis and saved with
its hash:

- setup commands
- the failing command
- expected error text (optional)
- regression commands
- working directory
- timeout

The controller owns these commands and runs them itself. No agent can change them,
and no proposal has a field for them.

The target failure counts as reproduced only if setup succeeded, the failing
command ran and failed, and its output contains the expected error if one was
given. Otherwise:

| What happened | Outcome |
|---|---|
| Setup failed | `setup_failed`. The target was never reached. To investigate the setup failure, the user makes that command the failing one. |
| The command failed with another error than expected | `different_failure` |
| The command passed | `not_reproduced` |
| A command took too long | `timed_out`, or `setup_failed` if it was a setup command |
| Its program isn't installed | `blocked` |
| Memory or disk ran out | `inconclusive` |
| The container broke | `error`. Not retried automatically. |
| The two runs differ | `unstable`, or `inconclusive` if the comparison is `uncertain` and no expected error was given |
| It failed, and no expected error was given | Reproduced. The report says that nobody confirmed it is the failure the user meant. |

## Failure fingerprints

A fingerprint is a summary for comparing failures. It never replaces the evidence:
it keeps references (command and line numbers) to the saved output, and the raw text
next to every normalized value. stdout and stderr are saved together, in the order they
were printed. "Raw" means as saved: secrets and control codes are already removed.

- **Normalized:** only what is known to vary between runs, such as temporary paths,
  memory addresses and log timestamps. What only may vary (durations, UUIDs, other
  temporary paths, a line number alone) makes the comparison `uncertain`, not `same`.
- **Kept:** all other numbers. `expected 3, got 4`, exit codes, ports, HTTP status
  codes, versions and line numbers can tell failures apart.
- **Comparison:** `same`, `different` or `uncertain`, with the reason. `uncertain`
  never counts as `same`.
- **Two runs that fail differently** are reported as `unstable`: "the two runs
  differed". The word "flaky" needs repeated runs of the same files, in the same
  image, that both pass and fail.

## What a result may claim

| Status | Meaning |
|---|---|
| `proposed` | The model suggested it. Nothing has been tested. |
| `supported` | An observation came out as predicted. |
| `refuted` | A valid experiment came out against the prediction. |
| `intervention_validated` | Changing the suspected cause removed the original failure. This is evidence, not proof of a unique root cause: another change might remove it too. |
| `repair_verified` | A patch based on it met the reproduction contract in a new container. |

Only code changes a status. An invalid or broken experiment changes nothing.

## Experiments

- The model writes the prediction before the experiment runs. Code checks it.
- Experiments of one round run in separate containers and don't see each other's
  results. The model sees all of them before the next round.
- They start from a **prepared image**: the repo with its setup done, saved before
  any experiment changes anything. It belongs to one investigation, contains no
  credentials, and is removed at the end.
- **Recorded for each investigation:** base and prepared image ids, the snapshot's
  hash, runtime versions, and installed dependency versions.
- **Interventions are structured** (an edit, an environment variable, a package or
  a runtime version), followed by the frozen failing command, run by the
  controller. Free commands are for observation only, and can at most support a
  hypothesis.
- **A control run** comes first: the failing command in the prepared image without any
  change. If it passes or fails differently there, no experiment runs.
- A changed runtime or list of dependencies has an effect only after the setup ran
  again, so the controller repeats it. It also checks that the new version is in use.

What the failing command did after a change, decided by code:

| Outcome | Meaning |
|---|---|
| `target_passes` | Evidence for the hypothesis. Not a verified repair. |
| `original_failure` | The fingerprints are the `same` |
| `different_failure` | May be progress or may hide the original failure. Never a repair. |
| `insufficient_evidence` | The comparison is `uncertain` |
| `observed` | An observation, which has no failing command to judge |
| `not_applied`, `timed_out`, `resource_limit`, `invalid`, `infrastructure_error`, `budget_exhausted`, `duplicate`, `cancelled` | Say nothing about the hypothesis |

A prediction is `contradicted` only by what is certain: the original failure is there
although it should be gone, or the command passes although it should fail as before. A
different failure leaves it `undecided`. A hypothesis's status is computed from all its
experiments together, so the order in which they finish doesn't matter.

Limits, each with a flag: number of experiments, time for each change or observation, and
time for everything after the reproduction. The failing command keeps the contract's limit.

### Policy, for experiments and patches alike

Protected: tests, test configuration, CI files, verification scripts, the script
behind the failing command, and the parts of `package.json` and `pyproject.toml`
that configure tests.

1. A proposal that touches a protected file is refused before it runs.
2. After each experiment, `docker diff` lists the changed files. It runs outside
   the container, so code inside can't alter its answer. Changed protected files
   make the experiment `invalid`: it is recorded, but isn't evidence.
3. Model-written commands and edits are never applied on the host. The host only
   checks them as data. Edits are applied, and the patch made, in a container where
   none of the repo's code has run.

Files are read from outside the container too. `docker diff` alone isn't enough: when a
folder is replaced by a link, it lists the folder as changed and says nothing about the
files in it. Before the failing command runs, the shell's functions and variables are
compared as well, because one could replace the command.

Not detected: a file that is changed and changed back, a changed test runner or other
program outside the repo, processes left behind by an installer, and code that fakes its
own output or exit code. A script that the contract runs with `python` or `node` is not
protected, because it may be the program that needs the repair.

These rules make cheating harder and visible. They are not a security guarantee: code
under test controls its own process and could fake its output.

## Verification

Written before the repairer. No model takes part.

1. Start from the original base image, never from a prepared one.
2. Copy in the frozen repo. Apply the exact saved patch, checked by its hash.
3. Recreate the environment with the frozen setup commands.
4. Run the frozen failing command and regression commands.
5. Compare with the same commands on the unpatched repo.

Tests are compared by name and outcome where the runner is supported (pytest and
`node --test` first): one that passed must still exist and pass, and may not become
skipped. Elsewhere only exit codes are compared, and the report says so.

| Outcome | Exit code | Meaning |
|---|---|---|
| `verified_with_regression_tests` | 0 | The failing command passes, and so does everything that passed before |
| `verified_reproduction_only` | 3 | The failing command passes, but there were no usable regression tests |
| `diagnosed` | 1 | A validated hypothesis, but no verified repair |
| `blocked` | 4 | Needs a secret or service that isn't available |
| `setup_failed`, `different_failure`, `not_reproduced`, `unstable`, `timed_out`, `inconclusive` | 5 | No conclusion about the failure |
| `error` | 2 | Newcomer itself could not run |
| `cancelled` | 130 | Stopped with Ctrl+C. The trace is kept |

Every report lists its limits: what was not compared, which tests already failed,
and that a person should read the patch.

## Stages

One at a time. Each ends with tests, real output and approval.

| Stage | Builds | Accepted when |
|---|---|---|
| 0. Foundations | Start and end of long output, optional server watcher, frozen repo, container slots, prepared images, `investigate` reserved in the CLI | All earlier tests pass unchanged in meaning; every change has a test |
| 1. Reproduce | `ReproductionSpec`, profile, fingerprints, event store, six broken sample repos (three per language) | All six reproduce twice as `same`; every row of the reproduction table is tested |
| 2. Experiments | Runner, two slots, policy on experiments | Never more than two at once; an experiment that edits a test is `invalid`; a cancel leaves nothing behind |
| 3. Verify | Patches, verifier, test comparison | Six handwritten fixes pass; deleted, renamed, skipped and weakened tests are rejected |
| 4. Investigate | Hypotheses, engine | Every outcome is tested with the fake model; then one live run per sample repo |
| 5. Repair | Repairer, report, patch file, trace | At least 4 of 6 repaired live, and no false "verified" |
| 6. API | FastAPI, events | A page that reconnects misses no event |
| 7. Page | Timeline, hypotheses, experiments, diff | Finished and live runs both display correctly |
| 8. Release | README, demo, evaluation on real repositories | See below |
| Stretch: benchmark | Direct repair against hypothesis-driven repair | See below |

**Decision point after stage 4:** if fewer than 4 of 6 causes are right, narrow the
scope to dependency, runtime and configuration faults before continuing.

If time runs short, cut in this order: live updates on the page, the page, the API.

### Benchmark (after stage 5, optional)

Two agents with the same model, time, model-call, container and patch limits, and the
same verifier. One repairs directly; the other investigates first. Recorded for each:
verified repairs, rejected candidates, run time, tokens and regressions seen. All runs
are reported, including failed ones.

### Evaluation on real repositories (stage 8)

Sample repos alone don't make this ready to show. The release needs real failures from
open-source projects:

- The list is written down before any run: repository, commit, failing command,
  failure description, expected outcome and why it was chosen.
- Code and prompts are frozen during the evaluation, and each case runs once.
- Every listed case is reported, including failures and ones that could not run.
- Nothing is sent to those projects: no issues and no pull requests.

## Left out for now

Applying patches, monorepos, services such as PostgreSQL, yarn, pnpm and Poetry,
starting runs from the browser, and resuming after a crash.
