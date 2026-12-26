<p align="center">
  <a href="https://sherawatkamal.github.io/Newcomer/">
    <picture>
      <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/sherawatkamal/Newcomer/main/docs/images/banner-dark.webp">
      <source media="(prefers-color-scheme: light)" srcset="https://raw.githubusercontent.com/sherawatkamal/Newcomer/main/docs/images/banner-light.webp">
      <img src="https://raw.githubusercontent.com/sherawatkamal/Newcomer/main/docs/images/banner-dark.webp" alt="Newcomer. AI debugging. Backed by evidence." width="100%">
    </picture>
  </a>
</p>

<p align="center">
  <a href="https://pypi.org/project/newcomer/"><img src="https://img.shields.io/pypi/v/newcomer?label=PyPI&color=2f6bdb" alt="PyPI version"></a>
  <a href="https://github.com/sherawatkamal/Newcomer/blob/main/pyproject.toml"><img src="https://img.shields.io/python/required-version-toml?tomlFilePath=https%3A%2F%2Fraw.githubusercontent.com%2Fsherawatkamal%2FNewcomer%2Fmain%2Fpyproject.toml&label=Python&color=2f6bdb" alt="Supported Python versions"></a>
  <a href="https://github.com/sherawatkamal/Newcomer/actions/workflows/ci.yml"><img src="https://img.shields.io/github/actions/workflow/status/sherawatkamal/Newcomer/ci.yml?branch=main&label=CI" alt="CI status"></a>
  <a href="https://github.com/sherawatkamal/Newcomer/blob/main/LICENSE"><img src="https://img.shields.io/github/license/sherawatkamal/Newcomer?label=License&color=0b7f70" alt="License"></a>
  <a href="https://github.com/sherawatkamal/Newcomer/releases"><img src="https://img.shields.io/github/v/release/sherawatkamal/Newcomer?include_prereleases&label=Release&color=8f6000" alt="Latest release"></a>
</p>

<p align="center">
  <a href="https://sherawatkamal.github.io/Newcomer/">Website</a> &nbsp;·&nbsp;
  <a href="https://sherawatkamal.github.io/Newcomer/documentation/">Documentation</a> &nbsp;·&nbsp;
  <a href="https://pypi.org/project/newcomer/">PyPI</a> &nbsp;·&nbsp;
  <a href="https://github.com/sherawatkamal/Newcomer/releases/tag/v0.1.0-alpha">Release</a> &nbsp;·&nbsp;
  <a href="https://github.com/sherawatkamal/Newcomer/issues">Issues</a>
</p>

Newcomer finds out why a command fails, and tests whether a repair really works. It reproduces the failure in clean Docker
containers, tests competing explanations with controlled experiments, and checks every proposed patch from scratch.
A local AI model suggests causes and repairs. Ordinary code runs them and decides what the results show.

> **Developer Preview (0.1.0-alpha).** Reproducing failures, running your own experiments and verifying your own patches
> are usable today and need no model. **AI diagnosis and repair are experimental and fail more often than they succeed.**
> Read every patch before you apply it.

<p align="center">
  <img src="https://raw.githubusercontent.com/sherawatkamal/Newcomer/main/docs/images/dashboard.webp" alt="The Newcomer dashboard after an investigation of the project order-total. The stages Reproduce, Diagnose, Repair and Verify were reached, the repair is verified, and a timeline shows the seven containers that ran." width="100%">
</p>
<p align="center"><sub>The local dashboard after a real investigation of a small sample project.</sub></p>

## Quick start

You need macOS or Linux with Python 3.11 or newer, Git, and Docker running. In a virtual environment:

```sh
python3 -m venv newcomer-env && . newcomer-env/bin/activate
pip install 'newcomer[web]==0.1.0a0'

newcomer doctor    # shows what is missing on your computer, and changes nothing
newcomer serve     # opens the dashboard
```

For AI diagnosis and repair, also install [Ollama](https://ollama.com) and download the default model, about 8 GB:

```sh
ollama pull qwen3.5:9b
```

**Command line only.** Without the dashboard, there are fewer dependencies:

```sh
pip install 'newcomer==0.1.0a0'
```

The first investigation builds a container image of about 2 GB, which takes a few minutes. Later ones reuse it.

## Why Newcomer?

A patch that makes an error disappear can still be wrong. It may hide the problem, break something else, or work only
on one computer. When a model writes the patch and also reports that it works, you have only its word.

Newcomer separates the two:

| The model proposes | Code executes and decides |
|---|---|
| Possible causes | Whether the failure can be reproduced |
| Experiments, each with a predicted outcome | Whether an experiment matched its prediction |
| A diagnosis that refers to its experiments | Whether a change touches tests or other protected files |
| A patch | Whether the repair is verified, needs review or is rejected |

The model has no way to set a result. If no experiment supports a diagnosis, it is refused, however confident it sounds.

## Key features

- **Reproducible failures.** Your command runs twice, each time in a new container. The investigation goes on only if both runs
  fail in the same way.
- **Competing hypotheses.** The model must propose at least two explanations before it can test one. *Experimental*
- **Controlled experiments.** Each one makes a stated change, such as an edit or a package version, with a prediction written
  beforehand.
- **Evidence-backed patches.** A repair starts from a diagnosis that an experiment supports. *Experimental*
- **Independent verification.** The patch is applied to a fresh copy, everything is installed again, and your tests are
  compared with a run without the patch. No model takes part.
- **Protected tests.** Changes to tests, their settings or CI files are refused, so a repair can't pass by weakening the check.
- **Local by design.** The dashboard, the records and the default model server run on your computer. No account is needed.
- **Nothing applied for you.** You get a patch file to read, and apply it yourself with `git apply`.

Newcomer can also [test a README](#test-a-readme): an agent follows it like a new user and reports where it gets stuck.

## How it works

<p align="center">
  <a href="https://sherawatkamal.github.io/Newcomer/architecture/">
    <picture>
      <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/sherawatkamal/Newcomer/main/docs/images/workflow-dark.svg">
      <source media="(prefers-color-scheme: light)" srcset="https://raw.githubusercontent.com/sherawatkamal/Newcomer/main/docs/images/workflow-light.svg">
      <img src="https://raw.githubusercontent.com/sherawatkamal/Newcomer/main/docs/images/workflow-dark.svg" alt="Four stages. Reproduce: run the failing command twice in clean containers. Investigate, experimental: test competing causes with controlled changes. Repair, experimental: turn the evidence into a small patch. Verify: check the patch in a clean container, without a model." width="100%">
    </picture>
  </a>
</p>

1. **Reproduce.** The setup, the failing command and the checks are fixed first. The agents can't change them later.
2. **Investigate.** Each explanation is tested by a change in a container of its own. A change that removes the failure is
   evidence for a cause, not proof that it is the only one.
3. **Repair.** The change that worked becomes a patch. If it isn't a lasting fix, such as a variable set in the container, the
   model writes one.
4. **Verify.** The patch must remove the failure in a new container without breaking a test that passed before.

You choose how far to go. Reproducing needs no model, and you can supply your own explanations and patches for the other steps.

## Usage

### Dashboard

```sh
newcomer serve
```

Select **New investigation**, enter the path of a Git repository and the command that fails, and choose Reproduce, Diagnose or
Repair. You can follow each container, experiment and event live, cancel at any time, and review the patch at the end.

<p align="center">
  <img src="https://raw.githubusercontent.com/sherawatkamal/Newcomer/main/docs/images/investigation.gif" alt="A recorded investigation in the dashboard: the command npm test fails in two containers, the model proposes three causes, an experiment supports the first one, the patch is verified in a new container and then shown for review." width="100%">
</p>
<p align="center"><sub>Screens of one real run with the local model <code>qwen3.5:9b</code>. It took two minutes. Waiting times are cut, and the elapsed time is shown.</sub></p>

The dashboard listens only on your own computer, and only the link printed in the terminal gives access. See
[its documentation](https://github.com/sherawatkamal/Newcomer/blob/main/docs/dashboard.md).

### Command line

Try it on a tiny project that always fails. This needs Docker, but no model:

```sh
mkdir demo && cd demo && git init -q
echo 'raise KeyError("demo")' > app.py && git add app.py
newcomer investigate . --command "python3 app.py" --expect KeyError --no-setup
```

```text
Reproduced. The command failed in the same way in 2 of 2 new containers.

  Command    python3 app.py
  Setup      none
  Expected   KeyError
  Error      KeyError: 'demo'
  At         app.py:1
  Run 1      failed, exit code 1
  Run 2      failed, exit code 1
  Ran on     Python 3.14.11, Debian GNU/Linux 13 (trixie), aarch64
  Compared   same. The exit code, the errors, their messages and places are the
             same.
```

On your own project, add an option to go further:

```sh
newcomer investigate path/to/repo --command "npm test"              # reproduce
newcomer investigate path/to/repo --command "npm test" --diagnose   # and look for the cause
newcomer investigate path/to/repo --command "npm test" --fix        # and write and verify a patch
```

`newcomer investigate --list` shows saved investigations, from the dashboard too, and `--show ID` opens one again.

### Command reference

<details>
<summary><b>Results and exit codes</b></summary>

<br>

With a repair to verify:

| Verdict | Exit code | Meaning |
|---|---|---|
| `verified` | 0 | The failure is gone, and every test that passed before still passes, compared by name |
| `target_resolved` | 3 | The failure is gone, but it wasn't shown test by test that nothing else broke. Needs your review |
| `rejected` | 1 | It still fails, breaks something, fails an `--accept` check, or touches protected files |
| `inconclusive` | 5 | Not enough evidence |
| `error` | 2 | The check itself failed |

Without one, the exit code is 1 if the failure was reproduced, 5 if it wasn't or the answer isn't clear, 4 if something
needed isn't available, and 2 for an error. If `--fix` finds no acceptable repair, you still get the diagnosis, with exit code 1.

`verified` needs the name and result of every test, from every test command. Newcomer can read them for pytest, `node --test`
and Mocha. For `unittest` it gets only numbers, and for other programs, such as Jest or a linter, only an exit code. That is
enough to reject a repair, but not to call it verified.

</details>

<details>
<summary><b>Setup, expected errors and extra checks</b></summary>

<br>

| Option | Meaning |
|---|---|
| `--expect TEXT` | Part of the error you see, so that another error isn't mistaken for it |
| `--setup COMMAND` | A setup command. Found automatically for Python projects with pip and Node.js projects with npm |
| `--no-setup` | The project needs no setup |
| `--check COMMAND` | A command that must *still* work with the repair. One that already fails counts for nothing |
| `--accept COMMAND` | A check of the behavior you expect. It must succeed with the repair, also if it fails now |
| `--model NAME` | Another Ollama model |
| `--max-rounds`, `--max-experiments`, `--max-observations`, `--max-repairs`, `--max-tokens`, `--max-minutes` | Limits for the agents |

For example, for a cache that should keep values for 15 minutes:

```sh
newcomer investigate path/to/repo --command "node src/main.js" --fix \
  --accept "node -e 'require(\"assert\").equal(require(\"./config/default.json\").cacheSeconds, 900)'"
```

All checks are fixed before the investigation starts. The model sees an `--accept` check only if it fails, and a repair can't
change a file that only this command names. A repair can't add files, rebuild a lockfile, or change the Python or Node.js
version that the setup uses. For all options, run `newcomer investigate --help`.

</details>

<details>
<summary><b>Test your own explanations, without a model</b></summary>

<br>

Write down the suspected cause, what to change and what you expect, for example in `plan.json`:

```json
{
  "hypotheses": [
    { "id": "H1", "statement": "Werkzeug 3 is too new for Flask 2.0", "category": "dependency" }
  ],
  "experiments": [
    {
      "hypothesis_id": "H1",
      "action": {
        "kind": "intervene",
        "changes": [{ "kind": "package", "language": "python", "name": "werkzeug", "version": "2.3.8" }]
      },
      "expectation": { "kind": "target", "result": "passes" }
    }
  ]
}
```

```sh
newcomer investigate path/to/repo --command "python -m pytest" --experiments plan.json
```

Each experiment runs in a container of its own, two at a time if there is enough memory. A change can be a `package`, a
`runtime` version, an environment `variable` or an `edit` of a file. An experiment that changes protected files doesn't count.

</details>

<details>
<summary><b>Verify your own repair, without a model</b></summary>

<br>

Write the repair as exact edits, for example in `repairs.json`. `old` must occur exactly once in the file:

```json
{
  "repairs": [
    {
      "explanation": "Rounding up creates cents, so round down and hand out the rest",
      "edits": [{ "path": "src/split.js", "old": "Math.round(", "new": "Math.floor(" }]
    }
  ]
}
```

```sh
newcomer investigate path/to/repo --command "npm test" --repairs repairs.json
```

Newcomer turns the edits into a Git patch, applies it to a fresh copy in a new container, installs everything again and
compares each test with a run without the patch. The patch is saved in `~/.newcomer/patches/`. You get a warning if it
seems to contain a secret.

</details>

<details id="test-a-readme">
<summary><b>Test a README</b></summary>

<br>

An agent follows the README of a project like a new user, in a clean container. This needs the local model, and was tried mainly
on small sample projects.

```sh
newcomer path/to/repo
```

| Result | Exit code | Meaning |
|---|---|---|
| passed | 0 | The project worked by following the README. Newcomer checks this itself and doesn't rely on the agent's word |
| stuck | 1 | The README is missing something or is wrong |
| passed with README gaps | 3 | It worked, but the README left something out |
| blocked | 4 | The README asks for something that isn't available in the test, such as a paid account |
| inconclusive | 5 | The test itself went wrong. This says nothing about the README |

Exit code 2 means that the test could not run, and 130 that you stopped it. A Markdown report and a JSON file are saved in
`~/.newcomer/reports/`, or in another folder with `--out`. To rebuild a report, run `newcomer report path/to/log.json`. To run
one command on a fresh copy of a repository, use `newcomer path/to/repo --run "ls -la"`.

</details>

## A real investigation

`order-total` is a small sample project made for this demonstration. One of its seven tests fails: an order of $1,280.00
is added up as $38.95. This is what `newcomer investigate --show` prints about the run in the animation above, shortened:

```text
Repair verified. The original failure is gone, and every test that passed
before still passes.

  [x] Failure reproduced in 2 new containers
  [x] Diagnosis supported by experiments
  [x] Cause confirmed by a change that removed the failure (H1)
  [x] Repairs proposed: 1
  [x] Failure gone in another new container, with the saved patch
  [x] What worked before still works
  [ ] No checks of the behavior (--accept)

  Before/now npm test: 6 passed, 1 failed -> 7 passed
```

The model proposed three causes. The first one predicted that removing the comma from prices like `$1,250.00` would
make the test pass, and it did. The other two were never tested, and the record says so.

<p align="center">
  <img src="https://raw.githubusercontent.com/sherawatkamal/Newcomer/main/docs/images/hypotheses.webp" alt="Three hypotheses. The first says that readPrice doesn't handle commas, and its experiment came out as predicted. The other two are still marked as proposed." width="100%">
</p>

The change became a patch, which Newcomer checked in another container and then showed for review:

<p align="center">
  <img src="https://raw.githubusercontent.com/sherawatkamal/Newcomer/main/docs/images/patch-review.webp" alt="The review page of the patch: one changed line in src/prices.js. Without the patch, six tests passed and one failed. With it, all seven pass." width="100%">
</p>

This is one successful run on a simple bug, not a sign of how often it works. Three recorded runs on public projects show more,
including a wrong patch:

| Project | Kind of run | Result by Newcomer | Was the patch right? |
|---|---|---|---|
| [humanize](https://github.com/sherawatkamal/Newcomer/blob/main/docs/demos/humanize/report.txt) | **Development rerun**, after Newcomer was improved with this case in view | `verified` | Yes |
| [listmonk-mcp](https://github.com/sherawatkamal/Newcomer/blob/main/docs/demos/listmonk-mcp/report.txt) | Evaluation | `target_resolved`, needs review | Only with version 2 of a dependency |
| [graphql-upload-minimal](https://github.com/sherawatkamal/Newcomer/blob/main/docs/demos/graphql-upload-minimal/report.txt) | Evaluation | `target_resolved`, needs review | **No**, it is incomplete |

You can replay all three in the [playground](https://sherawatkamal.github.io/Newcomer/playground/).

## Architecture

<p align="center">
  <a href="https://sherawatkamal.github.io/Newcomer/architecture/">
    <picture>
      <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/sherawatkamal/Newcomer/main/docs/images/architecture-dark.svg">
      <source media="(prefers-color-scheme: light)" srcset="https://raw.githubusercontent.com/sherawatkamal/Newcomer/main/docs/images/architecture-light.svg">
      <img src="https://raw.githubusercontent.com/sherawatkamal/Newcomer/main/docs/images/architecture-dark.svg" alt="A diagnostic agent sends experiments to the experiment controller and gets results back. A supported diagnosis goes to the repair agent, which sends a patch to the verifier and gets a verdict back. The controller and the verifier follow a contract that was fixed first, and run everything in isolated containers." width="100%">
    </picture>
  </a>
</p>

- **Contract.** The setup, failing command, expected error and checks. The agents have no way to edit it.
- **Agents.** Two model-driven parts propose experiments and patches. They run on your computer and talk only to your model server.
- **Controller and verifier.** Ordinary code that runs the proposals, compares outcomes and decides every status.
- **Containers.** All project code runs here. They get the files that Git tracks, but no host folders, environment variables or keys.
- **Records.** Every event, output and decision is saved on your computer, in `~/.newcomer/investigations.db`.

Programs can start and read investigations through the
[documented interfaces](https://github.com/sherawatkamal/Newcomer/blob/main/docs/investigate-interfaces.md).

## Evaluation and limitations

We ran Newcomer once on each of eight failures of public projects, with `qwen3.5:9b`:

| Outcome | Projects |
|---|---|
| Right patch | 3 of 8 |
| Wrong patch that passed the failing command, marked as needing review | 1 of 8 |
| No patch | 4 of 8 |
| Marked `verified` | 0 of 8 |

Eight projects are too few for a success rate. The AI assistant that helped to write Newcomer chose the cases and graded the patches,
and nobody has reviewed them independently. See [all results, with the failures](https://github.com/sherawatkamal/Newcomer/blob/main/docs/investigate-evaluation.md).

- **`verified` doesn't mean correct.** Tests can miss mistakes, and `target_resolved` says even less. Read the patch.
- **Few test runners are read in full.** Only pytest, `node --test` and Mocha name every test. With others, no repair can be `verified`.
- **Setup is found for pip and npm only.** For other projects, give the setup commands yourself.
- **One model was tried.** Others may do better or worse.
- **Newcomer can't fix a README yet.** It only reports the gaps.

### Security

Containers are not a perfect boundary, so don't run code that you believe is hostile. They can't reach your computer's own services
or your local network, but they **do have internet access**, because installing packages needs it. Code in the repository could
use that to send data out.

Parts of your code, the README and command output are sent to the model. Newcomer only talks to a model server on your own
computer, and refuses models that Ollama says run in its cloud. It can't check what that server does after that. To turn off
[Ollama's cloud features](https://docs.ollama.com/faq#how-do-i-disable-ollama-cloud-features) altogether, start Ollama with
`OLLAMA_NO_CLOUD=1`.

Saved reports and records contain output of your project. Newcomer hides what looks like a password or key, but can miss some. Look
through them before you share them. To report a vulnerability, see
[SECURITY.md](https://github.com/sherawatkamal/Newcomer/blob/main/SECURITY.md).

## System requirements

| | Needed for | Details |
|---|---|---|
| macOS or Linux | Everything | Windows is not supported |
| Python | Everything | 3.11 or newer |
| Git | Everything | The project must be a Git repository. Only tracked files are copied |
| Docker | Everything | Installed and running. The container image takes about 2 GB |
| [Ollama](https://ollama.com) | AI diagnosis, AI repair, README tests | A model that can use tools. The default, `qwen3.5:9b`, is a download of about 8 GB and needs about 8 GB of free memory, on top of what Docker uses |

The package contains the built dashboard, so you need no Node.js, npm or uv.

## Documentation

| | |
|---|---|
| [User guide](https://sherawatkamal.github.io/Newcomer/documentation/) | Installation, first run, dashboard and results |
| [Dashboard](https://github.com/sherawatkamal/Newcomer/blob/main/docs/dashboard.md) | Options, security and the local API |
| [Interfaces](https://github.com/sherawatkamal/Newcomer/blob/main/docs/investigate-interfaces.md) | Use Newcomer from other programs |
| [Evaluations](https://github.com/sherawatkamal/Newcomer/blob/main/docs/investigate-evaluation.md) | Every recorded result, with the methods and limits |
| [Example investigations](https://github.com/sherawatkamal/Newcomer/blob/main/docs/demos/README.md) | Three runs in full |
| [Changelog](https://github.com/sherawatkamal/Newcomer/blob/main/CHANGELOG.md) | What changed in each version |

## Roadmap

The features of the investigation engine are frozen during the alpha. The work now is on fixing defects, and on learning from people
who use Newcomer on real projects. What comes after that depends on their reports, so there are no promised features or dates.

To suggest a direction or follow the work, see the [issues](https://github.com/sherawatkamal/Newcomer/issues).

## Contributing and feedback

Reports of what went wrong on a real project help most. [Open an issue](https://github.com/sherawatkamal/Newcomer/issues/new) with
the output of `newcomer doctor`, the command that you ran and what you expected. Remove keys and private code first.

Fixes are welcome. Please open an issue before a large change. To work on the source, you need [uv](https://docs.astral.sh/uv/):

```sh
git clone https://github.com/sherawatkamal/Newcomer.git
cd Newcomer
uv run newcomer doctor
```

[CONTRIBUTING.md](https://github.com/sherawatkamal/Newcomer/blob/main/CONTRIBUTING.md) has the tests and rules. To run the dashboard
from the source, [build its pages first](https://github.com/sherawatkamal/Newcomer/blob/main/docs/dashboard.md#develop).

## License

Newcomer is under the [Apache License 2.0](https://github.com/sherawatkamal/Newcomer/blob/main/LICENSE). The repository also contains
parts of public projects that it was tried on, under
[their own licenses](https://github.com/sherawatkamal/Newcomer/blob/main/THIRD_PARTY_NOTICES.md).
