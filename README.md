# Newcomer

Newcomer tests whether a new user can get your project running using only its
README. It copies your repo into a fresh Docker container, where an AI agent
follows the README and reports where it gets stuck.

> **Early development.** Newcomer can test a README with a local AI model. It
> can't write a full report or suggest fixes yet, and it isn't on PyPI yet.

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

The result is one of these:

- **passed**: the project worked by following the README. Newcomer checks this
  itself and doesn't rely on the agent's word.
- **passed with README gaps**: it worked, but the README left something out.
- **stuck**: the README is missing something or is wrong.
- **blocked**: the README asks for something that isn't available in the test,
  such as a paid account.
- **inconclusive**: the test itself went wrong. This says nothing about the README.

The exit code is 0 for "passed", 1 for any other result, and 2 for an error. The
full log of each run is saved in `~/.newcomer/reports/`. It includes the output
of your project's commands.

To choose another Ollama model, pass `--model`. For all options, run
`uv run newcomer --help`.

## Run a single command

To run one command on a fresh copy of a repo, without a model:

```sh
uv run newcomer path/to/repo --run "ls -la"
```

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
