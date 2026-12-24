# Newcomer

Newcomer tests whether a new user can get your project running using only its
README. It copies your repo into a fresh Docker container, where an AI agent
follows the README and reports where it gets stuck.

> **Early development.** Only the sandbox works so far: you can run a single
> command on a fresh copy of a repo. The agent isn't built yet, and Newcomer
> isn't on PyPI yet.

## Requirements

- **macOS or Linux.** Windows is not supported for now.
- Python 3.11 or newer, and [uv](https://docs.astral.sh/uv/)
- Docker, installed and running
- Git

## Try the sandbox

From this folder, pass the root folder of any git repository:

```sh
uv run newcomer path/to/repo --run "ls -la"
```

The first run builds a container image of about 2 GB, which takes a few minutes.

## Safety

The repo's code runs only inside the container, which gets no host folders, no
environment variables and no keys, and is always removed afterwards. Only files
tracked by git are copied in.

The container does have internet access, because installing packages needs it.
Code in the repo could use that to send data out, or to reach services on your
local network. Containers are also not a perfect boundary, so don't run code
you believe is hostile.
