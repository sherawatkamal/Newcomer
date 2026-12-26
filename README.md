# Newcomer

Newcomer runs your project in fresh Docker containers, with an AI model on your own computer. It does two things:

- **Investigate a failing command.** It reproduces the failure, tests competing explanations in separate
  containers, and tries to write a patch. The patch is checked from scratch, and you apply it yourself.
- **Test a README.** An agent follows it like a new user, and reports where it gets stuck.

> **This is a Developer Preview (alpha). Finding causes and writing repairs without a person is experimental and
> fails more often than it works.** In single runs on eight failures of public projects, it wrote three right patches and
> one wrong one, and none of them reached "Repair verified". Read every patch before you use it. See
> [all results](https://github.com/sherawatkamal/Newcomer/blob/main/docs/investigate-evaluation.md), including the failures.

| Part | State |
|---|---|
| Reproduce a failure, run your own experiments, verify your own repair | Usable. Needs no model |
| Let the model find the cause (`--diagnose`) and repair it (`--fix`) | **Experimental** |
| Dashboard on your own computer (`newcomer serve`) | Usable |
| Test a README | Usable, tried mainly on small sample projects. It can't fix a README yet |

## Requirements

- **macOS or Linux.** Windows is not supported for now.
- Python 3.11 or newer
- Docker, installed and running
- Git
- [Ollama](https://ollama.com), installed and running, with a model that can use
  tools. The default is `qwen3.5:9b`, a download of about 8 GB. It needs about
  8 GB of free memory, on top of what Docker uses. Without a model, only the parts that
  need none work.

## Install

Newcomer is on [PyPI](https://pypi.org/project/newcomer/). In a virtual environment, install it with the dashboard:

```sh
python3 -m venv newcomer-env && . newcomer-env/bin/activate
pip install 'newcomer[web]==0.1.0a0'
```

The package contains the dashboard's built pages, so you need no Node.js, npm or uv. Then check your computer:

```sh
newcomer doctor
```

`doctor` checks all of the requirements, and says what to do about what is missing. It installs and
changes nothing.

### Command line only

Without the dashboard, there are fewer dependencies. Everything except `newcomer serve` works:

```sh
pip install 'newcomer==0.1.0a0'
```

### From the source

Only to change Newcomer itself. This needs [uv](https://docs.astral.sh/uv/):

```sh
git clone https://github.com/sherawatkamal/Newcomer.git
cd Newcomer
uv run newcomer doctor
```

Put `uv run` before the commands below. The dashboard's pages must be built first, which needs Node.js: see
[its documentation](https://github.com/sherawatkamal/Newcomer/blob/main/docs/dashboard.md#develop).

## Test a README

Download the model once:

```sh
ollama pull qwen3.5:9b
```

Pass the root folder of any git repository:

```sh
newcomer path/to/repo
```

The first run builds a container image of about 2 GB, which takes a few minutes.
After that, a small project takes one or two minutes.

The result is one of these. In CI, use the exit code to tell them apart:

| Result | Exit code | Meaning |
|---|---|---|
| passed | 0 | The project worked by following the README. Newcomer checks this itself and doesn't rely on the agent's word. |
| stuck | 1 | The README is missing something or is wrong. |
| passed with README gaps | 3 | It worked, but the README left something out. |
| blocked | 4 | The README asks for something that isn't available in the test, such as a paid account. |
| inconclusive | 5 | The test itself went wrong. This says nothing about the README. |

Exit code 2 means that the test could not run, for example because Docker isn't
running. If you stop it with Ctrl+C, the exit code is 130.

## Reports

A short report is printed at the end. Two files are saved in
`~/.newcomer/reports/`, or in another folder with `--out`:

- a Markdown report with every step, its result and its time
- a JSON file with all the details. Its `schema_version` goes up when a field
  changes its meaning or is removed.

They include the output of your project's commands. Newcomer hides anything that
looks like a password or key, but it can miss some, so look through a report
before you share it.

To rebuild the report of an earlier run from its JSON file, without running
anything:

```sh
newcomer report path/to/log.json
```

## Choose a model

To choose another Ollama model, pass `--model`. For all options, run
`newcomer --help`.

## Run a single command

To run one command on a fresh copy of a repo, without a model:

```sh
newcomer path/to/repo --run "ls -la"
```

## Investigate a failing command

> **Experimental with `--diagnose` and `--fix`.** They were only tried on small and medium projects, with a small model.

```sh
newcomer investigate path/to/repo --command "npm test" --fix
```

This reproduces the failure, finds the cause, writes a patch, and verifies that patch from scratch.
Your files are never changed: you get a patch to read and apply yourself. You can also run each
part alone, as described below.

### Reproduce a failure

```sh
newcomer investigate path/to/repo --command "npm test" --expect "503 !== 500"
```

This finds the setup commands in the project's files, then runs the setup and the
failing command twice, each time in a new container. It says whether the command
fails there, and whether it fails in the same way both times. This part uses no model.

Python projects with pip and Node projects with npm are supported. For others, give
the setup commands yourself with `--setup`. `--expect` is part of the error you see,
so that another error isn't mistaken for it.

Without a repair to verify, the exit code is 1 if the failure was reproduced, 5 if it wasn't or the answer isn't
clear, 4 if something needed isn't available, and 2 for an error.

### Let the model find the cause

```sh
newcomer investigate path/to/repo --command "npm test" --diagnose
```

A model on your computer reads the files it needs, suggests explanations, and tests them with
changes in separate containers. Newcomer, not the model, decides what each experiment showed. You
get the likely cause, the experiments behind it, and what was ruled out.

"A change confirms it" means that a change made the failure go away as predicted. It doesn't prove
that this is the only cause, and the model's explanation can still be wrong, so read it
critically. To limit the work, use `--max-rounds`, `--max-experiments`, `--max-observations`,
`--max-tokens` and `--max-minutes`. To choose another Ollama model, pass `--model`.

### Let it write the repair too

`--fix` does the same and goes on. If the change that worked only edited files, that change
becomes the patch. If it installed another version or set a variable in the container, the model
writes a lasting change instead, for example to `requirements.txt`. Every patch is verified as
described under "Verify a repair". If one is rejected, the model sees why and tries again, up to
`--max-repairs` times (default 3).

The report shows how far it got: reproduced, cause supported, cause confirmed by a change, repair
proposed, failure gone, and what worked before still works. Only if all of that holds is it "Repair
verified", with exit code 0. If the last point can't be shown test by test, the exit code is 3, and **the patch
may still be wrong**: your command passes, but the program may now do the wrong thing without an
error. In our own evaluations, three of ten accepted patches were like that. If no repair is accepted,
you still get the diagnosis, with exit code 1.

**Expect it to fail often.** With the small local model, single runs on eight failures of public projects gave three
right patches, one wrong one and four without a patch. None was "Repair verified". See the
[evaluations](https://github.com/sherawatkamal/Newcomer/blob/main/docs/investigate-evaluation.md), and [three example runs](https://github.com/sherawatkamal/Newcomer/blob/main/docs/demos/README.md).

### Say what the program should do

`--accept` adds a check of the behavior you expect. It must succeed with the repair, also if it
fails now. For example, for a cache that should keep values for 15 minutes:

```sh
newcomer investigate path/to/repo --command "node src/main.js" --fix \
  --accept "node -e 'require(\"assert\").equal(require(\"./config/default.json\").cacheSeconds, 900)'"
```

The check is fixed before the investigation starts. The model sees it only if it fails, together with
its output, and a file that only this command names can't be changed by a repair. `--check` is something
else: a command that must *still* work, so one that already fails counts for nothing.

It can't add new files, and it can't rebuild a lockfile. The Python or Node version that the setup uses
stays fixed, so it looks for a change to the code instead.

### Test your explanations

Write down what you think the cause is, what to change, and what you expect. For example,
in `plan.json`:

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

Each experiment runs in a container of its own, two at a time if there is enough memory.
Newcomer makes the change there, runs your command again and says what happened. A change
can be a `package`, a `runtime` version, an environment `variable` or an `edit` of a file.
Your own files are never changed.

An experiment that changes your tests, their settings or CI files doesn't count. If a
change makes the failure go away, that is evidence, not proof: another change might too.

### Verify a repair

Write the repair as exact edits: `old` must occur exactly once in the file. For example, in
`repairs.json`:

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

Newcomer turns the edits into a Git patch and applies it to a fresh copy in a new container.
There it installs everything again, runs your command and the project's tests, and compares each
test with a run without the patch. `--check` adds a command that must keep working, and `--accept` one
that must succeed whatever it did before. Your own files are never changed: `git apply` the saved patch yourself.

| Verdict | Exit code | |
|---|---|---|
| `verified` | 0 | The failure is gone, and every test that passed before still passes, compared by name |
| `target_resolved` | 3 | The failure is gone, but it wasn't shown test by test that nothing else broke. Needs your review |
| `rejected` | 1 | It still fails, breaks something, fails an `--accept` check, or touches tests, their settings or CI files |
| `inconclusive` | 5 | Not enough evidence |
| `error` | 2 | The check itself failed |

**`verified` needs the name and result of every test, from every test command.** Newcomer can read them for pytest,
`node --test` and Mocha. For `unittest` it gets only numbers, and for other programs, such as Jest or a
linter, only an exit code. That is enough to reject a repair that breaks something, but not to call it
verified, so the result is at most `target_resolved`. The same holds if names are missing or the output
was cut. The report shows what was compared.

"Verified" doesn't mean proven correct: tests can miss mistakes, so read the patch. It is saved unchanged
in `~/.newcomer/patches/`, and you get a warning if it seems to contain a secret.

The results and the output of the commands are saved on your computer, in
`~/.newcomer/investigations.db`. `--list` lists them, and `--show` with an investigation's ID shows one
again. Other programs can use both with `--json`: see [the interfaces](https://github.com/sherawatkamal/Newcomer/blob/main/docs/investigate-interfaces.md).

### Use the dashboard

To start, watch and read investigations in a browser, with `newcomer[web]` installed:

```sh
newcomer serve
```

It runs only on your computer, and only the link that it prints gives access. It uses the same verdicts as above, and never
applies a patch. While it runs an investigation, `newcomer investigate` can't start another. See [the dashboard's
documentation](https://github.com/sherawatkamal/Newcomer/blob/main/docs/dashboard.md).

## Safety

The repo's code runs only inside the container, which gets no host folders, no
environment variables and no keys, and is always removed afterwards. Only files
tracked by git are copied in.

The container does have internet access, because installing packages needs it.
Code in the repo could use that to send data out. It can't reach your computer's
own services or your local network. Containers are not a perfect boundary, so
don't run code you believe is hostile.

The README, the output of the project's commands and, with `investigate`, parts of the
code are sent to the model. Newcomer only talks to a model server on your own computer, and refuses
models that Ollama says run in its cloud. It can't check what that server does after that. To turn
off [Ollama's cloud features](https://docs.ollama.com/faq#how-do-i-disable-ollama-cloud-features) altogether,
start Ollama with `OLLAMA_NO_CLOUD=1`, or put `{"disable_ollama_cloud": true}` in
`~/.ollama/server.json`, and restart it.

To report a security problem, see [SECURITY.md](https://github.com/sherawatkamal/Newcomer/blob/main/SECURITY.md).

## Contributing and license

See [CONTRIBUTING.md](https://github.com/sherawatkamal/Newcomer/blob/main/CONTRIBUTING.md) and the [changes](https://github.com/sherawatkamal/Newcomer/blob/main/CHANGELOG.md).

Newcomer is under the [Apache License 2.0](https://github.com/sherawatkamal/Newcomer/blob/main/LICENSE). The repository also contains parts of public projects that it was
tried on, under [their own licenses](https://github.com/sherawatkamal/Newcomer/blob/main/THIRD_PARTY_NOTICES.md).
