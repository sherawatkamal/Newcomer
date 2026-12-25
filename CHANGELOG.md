# Changes

Versions follow [PEP 440](https://peps.python.org/pep-0440/): the tag `v0.1.0-alpha` is version `0.1.0a0` of the Python package.
Before 1.0, anything may change. What other programs can rely on is in
[the interfaces](docs/investigate-interfaces.md).

## 0.1.0-alpha (2026-12-25)

The first public version, a Developer Preview. Install it with `pip install 'newcomer[web]==0.1.0a0'`. That includes the
dashboard, and needs no Node.js, npm or uv.

### In it

- `newcomer investigate` reproduces a failing command in two new containers, runs your own experiments, and
  verifies your own patch from scratch. This needs no model.
- **Experimental:** `--diagnose` lets a local model look for the cause, and `--fix` also lets it write a patch.
- `verified` needs the name and result of every test, from every test command. Anything less is at most
  `target_resolved`, which a person must review.
- `newcomer serve` opens a dashboard on your own computer to start, watch and read investigations. Its key is never a cookie,
  so other local web servers don't get it. See [its documentation](docs/dashboard.md).
- `newcomer <path>` tests whether a new user can get a project running with its README.
- `newcomer doctor` checks that this computer has what Newcomer needs.

### Different from the version on TestPyPI

The trial version on TestPyPI has the same number, `0.1.0a0`, but lacks one correction. Opening the database of investigations
could drop a lock that the same program already held on it, so that a second program could write at the same time. That could
lead to errors or damage the history. It mattered mostly to programs that use Newcomer as a library.

### Known limits

- Repairs fail more often than they succeed. On eight public projects: three right patches, one wrong one, four without
  a patch, none `verified`. See [the evaluations](docs/investigate-evaluation.md).
- Newcomer can't fix a README.
- Only models served on your own computer are supported. It was tried with one, `qwen3.5:9b`.
- Python with pip and Node.js with npm are found automatically. Give the setup for anything else yourself.
- Only pytest, `node --test` and Mocha name every test. With others, no repair can be `verified`.
- The dashboard runs one investigation at a time, and never applies a patch.
- It was developed on a Mac with Docker Desktop, and is tested on Linux with a fake model. Windows is not supported.

The website in `website/` isn't part of the package. It shows three recorded investigations and all evaluation results.
