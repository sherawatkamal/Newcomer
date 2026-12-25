# Newcomer

Newcomer tests whether a new user can get your project running using only its
README. It copies your repo into a fresh Docker container, where an AI agent
follows the README and reports where it gets stuck.

> **Early development.** Newcomer can test a README with a local AI model and
> report the result. It can't fix a README yet, and it isn't on PyPI yet.

## Requirements

- **macOS or Linux.** Windows is not supported for now.
- Python 3.11 or newer, and [uv](https://docs.astral.sh/uv/)
- Docker, installed and running
- Git
- [Ollama](https://ollama.com), installed and running, with a model that can use
  tools. The default is `qwen3.5:9b`, a download of about 8 GB. It needs about
  8 GB of free memory, on top of what Docker uses.

## Test a README

Download the model once:

```sh
ollama pull qwen3.5:9b
```

From this folder, pass the root folder of any git repository:

```sh
uv run newcomer path/to/repo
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
uv run newcomer report path/to/log.json
```

## Choose a model

To choose another Ollama model, pass `--model`. For all options, run
`uv run newcomer --help`.

## Run a single command

To run one command on a fresh copy of a repo, without a model:

```sh
uv run newcomer path/to/repo --run "ls -la"
```

## Investigate a failing command

> **Being built.** It can reproduce a failure, but not explain or repair it yet.

```sh
uv run newcomer investigate path/to/repo --command "npm test" --expect "503 !== 500"
```

This finds the setup commands in the project's files, then runs the setup and the
failing command twice, each time in a new container. It says whether the command
fails there, and whether it fails in the same way both times. No model is used.

Python projects with pip and Node projects with npm are supported. For others, give
the setup commands yourself with `--setup`. `--expect` is part of the error you see,
so that another error isn't mistaken for it.

The exit code is 1 if the failure was reproduced, 5 if it wasn't or the answer isn't
clear, 4 if something needed isn't available, and 2 for an error.

The results and the output of the commands are saved on your computer, in
`~/.newcomer/investigations.db`. `--show` with an investigation's ID shows one again.

## Safety

The repo's code runs only inside the container, which gets no host folders, no
environment variables and no keys, and is always removed afterwards. Only files
tracked by git are copied in.

The container does have internet access, because installing packages needs it.
Code in the repo could use that to send data out. It can't reach your computer's
own services or your local network. Containers are not a perfect boundary, so
don't run code you believe is hostile.

The README and the output of the project's commands are sent to the model. Only
models on your own computer are supported so far, so they stay there.
