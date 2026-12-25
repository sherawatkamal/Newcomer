# Contributing

Newcomer is an alpha. Reports of what went wrong on a real project help most.

## Report a problem

Open an issue with the output of `newcomer doctor`, the command that you ran, and what you expected. For an investigation, add what
`newcomer investigate --show ID` prints. Read it first: it can contain your code, and secrets that Newcomer missed. For
security problems, see [SECURITY.md](SECURITY.md).

## Change something

Please open an issue before a large change. The engine of `investigate` is frozen for the alpha: fixes are welcome, new
abilities are not yet.

You need Python 3.11 or newer, [uv](https://docs.astral.sh/uv/), Git and Docker.

```sh
uv sync
uv run mypy && uv run ruff check src/newcomer tests tools && uv run ruff format --check src/newcomer tests tools
uv run pytest                 # fast, without Docker or a model
uv run pytest tests/docker    # real containers and no model, about 20 minutes
```

Some tests in `tests/docker` measure time and must run alone. `.github/workflows/ci.yml` shows which.

## Rules

- **Never run a project's code, or anything that a model wrote, outside a container.** `CLAUDE.md` has all the safety rules.
- The model proposes, and code decides. A model can never set a status or a result.
- Don't write code or prompts that fit the sample projects in `fixtures/` and `fixtures-investigate/`, or any evaluated project.
- Results of evaluations are never changed or removed, above all not the bad ones. Write down the cases before running them.
- A fix comes with a test that fails without it.
- Tests use the fake model. Those in `tests/live` use a real one and never run in CI.

By contributing, you agree that your work is under the [Apache License 2.0](LICENSE), as its section 5 says.
