# Make a release

Only the maintainer publishes. `.github/workflows/release.yml` builds the pages of the dashboard, writes their licenses next to
them, builds the package and checks that everything is in it. A tag only builds. Publishing is a separate step by hand.

## Once

1. In the repository's settings on GitHub: make `main` the default branch, turn on private vulnerability reporting, and
   create the environment `pypi` with yourself as required reviewer, limited to tags `v*`.
2. On PyPI, add a [pending trusted publisher](https://docs.pypi.org/trusted-publishers/creating-a-project-through-oidc/) for
   `newcomer`, with the workflow `release.yml` and the environment `pypi`. This doesn't reserve the name: it is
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
5. Push the tag. Download the packages from the run of *Release*, and try them on another computer.
6. To publish: *Actions > Release > Run workflow*, choose the **tag**, tick *publish*, and approve. A version on PyPI
   can never be replaced, only withdrawn.
7. Make a release on GitHub from the tag, marked as a pre-release, with the text of the changelog.
