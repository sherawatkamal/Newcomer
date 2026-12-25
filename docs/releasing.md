# Make a release

Only the maintainer publishes. `.github/workflows/release.yml` builds the pages of the dashboard, writes their licenses next to
them, builds the package and checks that everything is in it. A tag only builds. Publishing is a separate step by hand.

## Once

1. In the repository's settings on GitHub: make `main` the default branch, turn on private vulnerability reporting, and
   create the environments `testpypi`, and `pypi` with yourself as required reviewer, limited to tags `v*`.
2. On PyPI, add a [pending trusted publisher](https://docs.pypi.org/trusted-publishers/creating-a-project-through-oidc/) for
   `newcomer`, with the workflow `release.yml` and the environment `pypi`. Do the same on TestPyPI, a separate site with its own
   account, with the environment `testpypi`. This doesn't reserve the name: it is
   yours only after the first upload.

## Each time

1. Set `version` in `pyproject.toml`, and run `uv lock`. The tag `v0.1.0-alpha` belongs to version `0.1.0a0`.
2. Put the date in `CHANGELOG.md`. Check that the README still says what works, and what is experimental.
3. Try it as it will be installed:

   ```sh
   (cd dashboard && npm ci && npm run lint && npm test && npm run build)
   uv run python -m tools.web_licenses
   uv build --out-dir dist/new
   uv run python -m tools.check_dist dist/new --tag v0.1.0-alpha
   uvx --from dist/new/*.whl newcomer doctor
   ```

4. Push `main`, and wait until all of CI is green, with the container tests and macOS. Publishing refuses a commit for which
   it isn't. If GitHub had no free Mac, run the cancelled jobs again.
5. *Actions > Release > Run workflow* on `main`, with *testpypi*. Then install it from there on another computer:

   ```sh
   python3 -m venv try && . try/bin/activate
   # Dependencies first, from the real PyPI: anyone can put a package with the same name on TestPyPI.
   pip install "httpx2>=2.18" "packaging>=25" "pydantic>=2.12" "fastapi>=0.168" "uvicorn>=0.58"
   pip install --no-deps --index-url https://test.pypi.org/simple/ newcomer==0.1.0a0
   newcomer doctor
   ```

6. Push the tag, on a commit that CI has checked. This builds again. To publish: *Actions > Release > Run workflow*, choose the **tag** and *pypi*, and approve. A version on PyPI
   can never be replaced, only withdrawn.
7. Make a release on GitHub from the tag, marked as a pre-release, with the text of the changelog.

## Dependabot and the sample projects

`fixtures/` and `fixtures-investigate/` hold small projects that the tests use as input. Some pin old versions, because that is
the problem they exist to show. Nothing of them is in the package, Newcomer doesn't depend on what they name, and they run only
in containers. An alert for one of their files is not about Newcomer. Before you merge a pull request for one, check that the
sample still has its problem.

On 2026-12-25 all eight open alerts were about them. They stay open until this is done, after 0.1.0-alpha:

| Sample | Alerts | What to do |
|---|---|---|
| `parcel-rates` | 8 | pytest to 9.0.3 or newer (pull request 1). Its tests still pass |
| `guest-list` | 6 | The same for pytest |
| `guest-list` | 2, 3, 4, 7 | Werkzeug to 3.1.9 or newer (pull request 3). The sample still fails as it should, but `tests/broken_answers.py` and `tests/docker/test_experiments_repos.py` name the old version and must change with it |
| `guest-list` | 1, 5 | Don't merge pull request 2: with Flask 3 the sample's problem is gone. Look for a fixed Flask that still shows it. If there is none, dismiss them with this reason |

The recorded evaluations used the versions from before. Never change those records.
