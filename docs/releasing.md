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

4. Push `main`, and wait until CI is green, with the container tests.
5. *Actions > Release > Run workflow* on `main`, with *testpypi*. Then install it from there on another computer:

   ```sh
   python3 -m venv try && . try/bin/activate
   # Dependencies first, from the real PyPI: anyone can put a package with the same name on TestPyPI.
   pip install "httpx2>=2.18" "packaging>=25" "pydantic>=2.12" "fastapi>=0.168" "uvicorn>=0.58"
   pip install --no-deps --index-url https://test.pypi.org/simple/ newcomer==0.1.0a0
   newcomer doctor
   ```

6. Push the tag, which builds again. To publish: *Actions > Release > Run workflow*, choose the **tag** and *pypi*, and approve. A version on PyPI
   can never be replaced, only withdrawn.
7. Make a release on GitHub from the tag, marked as a pre-release, with the text of the changelog.
