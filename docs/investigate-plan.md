# Plan: `newcomer investigate`

Given a local Git repository and a failing command, Newcomer reproduces the
failure in a container, tests competing explanations in separate containers,
proposes a small patch, and checks that patch from scratch. It returns the patch,
an evidence report and a trace.

This is a second mode. README testing (`newcomer <path>`) keeps working as it does.

**Status:** Stages 0 to 3 are done.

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
| `weakened` | A valid experiment came out against its prediction. That speaks against this change or this observation, not against every form of the hypothesis, so it can still be validated. (Until stage 4 this was called `refuted`.) |
| `intervention_validated` | Changing the suspected cause removed the original failure. This is evidence, not proof of a unique root cause: another change might remove it too. |
| `target_resolved` | A patch based on it made the failing command pass in a new container, but nothing showed if the rest still works. |
| `repair_verified` | A patch based on it met the reproduction contract in a new container, and what passed before still passes. |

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
different failure leaves it `undecided`. An observation that fails with an exit code nobody
predicted is `insufficient_evidence`: its error may only repeat the text that was looked for.
A hypothesis's status is computed from all its experiments together, so the order in which they
finish doesn't matter. A failed change outweighs an observation in favor; a failed observation doesn't.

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

### Shared experiments

The same change, or the same observation, runs once per investigation. Every hypothesis that
asked for it in that round refers to the one run (`duplicate_of`) and is judged by its own prediction. If the
result was already known when the prediction was written, the prediction stays `undecided`: it
could no longer fail. Asking again for the same hypothesis with the same prediction is a `duplicate`.
What runs nothing new costs no experiment and no round.
Nothing is shared between investigations, so the files, the image and the contract are always the same.

## The Diagnostic Agent

A loop in `agent.py` around one conversation with the model. The prompt and tools are in
`agent_prompts.py` and are the same for every project.

1. The model gets the failure, its output, the code around it, the profile, the short lists of
   dependencies, the names of the files, and its limits. It asks for anything else.
   Settings of linters and long lists of similar files are left out or folded.
2. It answers with tool calls: `read_file`, `search_files`, `read_output`, `propose_hypotheses`,
   `abandon_hypothesis`, `test_change`, `observe`, `finish`.
3. All experiments of one reply run at the same time, up to two at once. They are a round if at least
   one of them changes something.
4. It sees what our code decided about each, and goes on as it likes. There is no fixed order.

- `builds_on` takes over the changes of an earlier experiment and adds more, for example after a
  `different_failure`. The new experiment still starts from the clean image, and its record lists
  every change. With `observe` it shows what those changes do. Otherwise an observation sees the
  original project, and its result says so. The observing command itself may not change any tracked file.
- A missing `hypothesis_id` is filled in only if the call names exactly one hypothesis elsewhere: in
  a description, or through the experiments it cites. The model is told. Otherwise it is refused.
- Looking and changing have separate limits: 6 rounds and 12 changes, 8 observations. After three
  observations without a change in between, the next is refused until a change was tested. An
  experiment that repeats an earlier one runs nothing and costs nothing. Its output can be read by its
  own id or by that of the first.
- For the whole conversation: 30 replies, 60 tool calls, 250000 tokens, 30 minutes. The report names the
  limit that ended it.
- After a `different_failure`, the model sees the new error with the changed code around it, and has to
  choose: correct the change, or build on it.
- Every request sends the whole conversation again. So a part of a file is 4000 characters, lines that
  are still in the conversation are not sent twice (a short part at most two more times), and from 12000
  tokens on, old replies are replaced by one line each. What was replaced can be asked for again.
- Reading in small steps wastes tokens, so a request for fewer than 40 lines gets the whole function or class
  around them, or at least 80 lines. The third part of one file comes with an outline of it. After six
  parts in a row, reading is refused until the model searches, tests or repairs something.
- A search shows the definition if it finds exactly one. Lock files can't be paged through: a
  search in them shows a package's whole entry.
- The size of the next request is what the server counted for the last one and its reply, plus an estimate of
  what is new, minus an estimate of what was removed. Both are guessed on the high side, and 6000 tokens stay free
  for the reply. Events have both numbers: `estimated_tokens` and the server's `input_tokens`.
- If the model server fails in a way that may pass (408, 429, 500, 502, 503, 504, or a lost connection), the same
  request is sent again after 2 and then 8 seconds, at most twice. Each retry counts as a reply in the limit,
  the time limit goes on, and a cancel ends the wait. Not sent again: other errors, replies that can't be read, and a
  reply that took longer than `--reply-timeout`. Events: `model_retried`, and `model_failed` with the last reason.
- No experiment before there are two hypotheses, so that something is compared.
- A refused call says why. A call may be repeated once; after that it is refused. Four
  replies in a row without a usable call end the investigation, and so do three refused claims.
- With `finish`, the model names a hypothesis and its evidence. `judge_claim()` checks that the
  ids exist and that an experiment of that hypothesis came out in its favor.
- Files come from the frozen repo. Long files and outputs are shown in parts, and the report
  counts how often something was shortened.
- Events hold what can be observed: messages, calls, refusals, results. Not the model's reasoning.

| Diagnosis | Exit code | Meaning |
|---|---|---|
| `intervention_validated` | 1 | A change that the hypothesis calls for removed the failure, as predicted. Not proof of the only cause, and not a verified repair. |
| `evidence_supported` | 1 | Only observations support it |
| `inconclusive` | 5 | No explanation is supported |
| `budget_exhausted` | 5 | Rounds, experiments, replies, time or context ran out. Also if the model breaks or gets stuck after that. |
| `blocked` | 4 | The failing command's own output names a service, account or key that isn't available. Whether the project should need it, our code can't tell. |
| `error` | 2 | The model or Docker broke, or the model made no usable calls |
| `cancelled` | 130 | Stopped |

**What our code can't check:** whether the explanation in words fits the change that was tested.
A change can work for another reason than the one the model gives. So the evaluation grades the
explanation by hand, apart from the validation.

## Verification

Written before the repairer. No model takes part.

1. **Policy.** The rules above, and for repairs also: at most 5 files and 200 changed lines, no
   Git settings, and no added text that skips tests, such as `pytest.skip`, in any file.
2. **Patch.** Exact edits become a patch: Git makes it in a container where none of the
   repo's code has run. It is saved unchanged, with its hash, readable only by the user.
3. **Baseline.** Setup, failing command and regression commands without a patch, in a new
   container from the base image. The failing command must fail as it did before.
4. **Clean run.** Another new container from the base image, never from a prepared one: copy in
   the frozen repo, apply the saved patch, check its hash and the resulting files, then run the
   same commands.
5. **Comparison**, by pure functions.

Protected files are read back from outside both containers and compared byte by byte with the
frozen repo. `docker diff` can't do that here: the repo is copied into a container of the base
image, so it lists every file as added.

**How tests are compared.** By name, if the names agree with the runner's own totals: pytest
(the controller asks for its JUnit file with `PYTEST_ADDOPTS`, set the same way with and without
the patch), `node --test` and Mocha. Mocha has no format for this that can't be mixed with the
tests' own output, so its normal output is read. Names count only if its indentation, totals and
list of failures agree, for one run whose output wasn't cut. Pending and skipped tests look the same
there. By totals and failing names for `unittest`, or if names and totals disagree. Otherwise by exit
code only.

**`verified` needs names, whatever the runner.** Every command that ran tests must give the name and
outcome of each test, with and without the patch. Totals or an exit code can show a regression, and then the
repair is rejected. If they show none, the comparison is `unproven` and the best verdict is
`target_resolved`, even if another command was compared by name. The same holds for a command that failed
before without saying which tests passed, and for tests that share a name, if one of them failed before and
one still does.
Older records keep their verdict. If it rests on totals or an exit code, `outcome.note` says so.

- A test that passed must still exist and pass. Skipped or missing is a regression.
- A test that failed before may go on failing. One that is gone makes the result `inconclusive`.
- The failing command must pass, and so must the test that failed in it. Exit code 0 isn't enough
  if tests fail, the test is skipped or gone, or the output still contains the original error.
- If the failing command runs tests, the ones in it that passed before count as well.

**Checks of the behavior.** `--accept` commands are part of the frozen contract. Each must succeed with
the patch, whatever it did before: a regression command that failed before counts for nothing, and
with a program that crashes, that is all of them. No agent sees the commands before one of them has
rejected a patch. A file that only such a command names is protected. They don't replace
regression evidence, so they alone don't make a repair `verified`.

**Environment.** System, runtimes, packages and shell variables are compared with the baseline.
Differences are only accepted if the patch changes a list of dependencies or a runtime version.
Otherwise the result is `inconclusive`.

| Verdict | Exit code | Meaning |
|---|---|---|
| `verified` | 0 | The original failure is gone, and every test that passed before still passes, by name |
| `target_resolved` | 3 | The original failure is gone, but what passed before could be compared only in part, or not at all |
| `rejected` | 1 | It breaks the policy, doesn't apply, leaves the failure, or breaks something |
| `inconclusive` | 5 | Not enough evidence, such as a timeout or an unexplained difference |
| `error` | 2 | The verification itself broke |

With several repairs, the first verdict in the order `verified`,
`target_resolved`, `error`, `inconclusive`, `rejected` gives the exit code.

**Not detected:** application code that pretends to succeed, such as one that knows the tests'
expected values; a change to a test runner while it runs; and a regression that no test covers. Each command runs once, so a flaky test
can cause a wrong rejection, or hide a regression. "Verified" never means proven correct.

The outcomes without a verified repair:

| Outcome | Exit code | Meaning |
|---|---|---|
| `reproduced` | 1 | No repair was given or verified |
| `blocked` | 4 | Needs a secret or service that isn't available |
| `setup_failed`, `different_failure`, `not_reproduced`, `unstable`, `timed_out`, `inconclusive` | 5 | No conclusion about the failure |
| `error` | 2 | Newcomer itself could not run |
| `cancelled` | 130 | Stopped with Ctrl+C. The trace is kept |

Every report lists its limits: what was not compared, which tests already failed,
and that a person should read the patch.

## The Repairer

`--fix` runs the Diagnostic Agent, and then `repair.py`:

1. **Hand-over.** The hypothesis whose claim was accepted. If the agent never got to claim one, a
   hypothesis that an experiment validated. Without either, no repair is tried.
2. **Reuse.** If the validated change is only edits of tracked files, exactly those edits are the first
   candidate. No model is called.
3. **Model.** Otherwise, or if that candidate was not accepted, the Repairer gets the failure, the
   cause, the change that worked, what it changed in the installed versions, what didn't work, and the
   files concerned. Its tools are `read_file`, `search_files`, `read_output`, `propose_repair` (exact
   edits) and `give_up`. It has no tool to run anything, and no field for a verdict.
4. **Verification** of every candidate as described above: policy, patch, baseline, clean run.
5. **Retry.** After a rejection, the model gets the failed checks, the broken tests and the output. At
   most 3 candidates, 20 replies, 40 tool calls, 250000 tokens and 30 minutes. The same edits are not verified twice.

| Outcome | Exit code | Meaning |
|---|---|---|
| `verified` | 0 | Accepted, with regression evidence |
| `target_resolved` | 3 | The failure is gone, but what passed before could be compared only in part, or not at all |
| `not_repaired`, `budget_exhausted` | 1 | No candidate was accepted. The diagnosis stays as it is. |
| `not_started` | as the diagnosis | There was no supported diagnosis |
| `error` | 2 | The model or the verification broke |
| `cancelled` | 130 | Stopped |

**Not possible yet:** new files, lockfiles that need new hashes, and repairs that declare another
runtime version, because the setup of the contract is frozen with the old one.

## Stages

One at a time. Each ends with tests, real output and approval.

| Stage | Builds | Accepted when |
|---|---|---|
| 0. Foundations | Start and end of long output, optional server watcher, frozen repo, container slots, prepared images, `investigate` reserved in the CLI | All earlier tests pass unchanged in meaning; every change has a test |
| 1. Reproduce | `ReproductionSpec`, profile, fingerprints, event store, six broken sample repos (three per language) | All six reproduce twice as `same`; every row of the reproduction table is tested |
| 2. Experiments | Runner, two slots, policy on experiments | Never more than two at once; an experiment that edits a test is `invalid`; a cancel leaves nothing behind |
| 3. Verify | Patches, verifier, test comparison | Six handwritten fixes pass; deleted, renamed, skipped and weakened tests are rejected |
| 4. Investigate | Hypotheses, Diagnostic Agent, shared experiments | Every outcome is tested with the fake model; then one live run per sample repo |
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
