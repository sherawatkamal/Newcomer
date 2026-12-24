"""Proves each sample repo in the real sandbox, using the README's own commands. No model."""

import asyncio
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import pytest

from newcomer.sandbox.image import ensure_image
from newcomer.sandbox.run_command import run_command_in_sandbox
from newcomer.sandbox.types import SandboxLimits
from tests.fixture_answers import FIXTURES, FixtureAnswer, ReadmeCommand
from tests.fixture_repos import fixture_repo, readme_commands, readme_sample_output, readme_url
from tests.helpers import git

BROKEN = [fixture for fixture in FIXTURES if fixture.problem]
each_fixture = pytest.mark.parametrize("fixture", FIXTURES, ids=lambda fixture: fixture.folder)
each_broken_fixture = pytest.mark.parametrize("fixture", BROKEN, ids=lambda fixture: fixture.folder)

LIMITS = SandboxLimits(lifetime_seconds=300)


@dataclass(frozen=True)
class Outcome:
    failed_step: ReadmeCommand | None
    exit_code: int
    output: str
    """Output of the last step reached. For a working web app, the page itself."""


@pytest.fixture(scope="session", autouse=True)
def image() -> str:
    return asyncio.run(ensure_image(print))


def run_in_sandbox(root: Path, command: str) -> str:
    result = asyncio.run(
        run_command_in_sandbox(root, command, limits=LIMITS, timeout_seconds=180, log=lambda _: None)
    )
    assert result.stopped_by is None, result.stdout
    return result.stdout


def follow_readme(root: Path, prerequisite: str = "true") -> Outcome:
    """Runs a README's own commands, in order, in one shell in the sandbox."""
    readme = (root / "README.md").read_text()
    commands = readme_commands(readme)
    url = readme_url(readme)

    script = ["exec 2>&1", f"{prerequisite} || exit 1"]
    for index, step in enumerate(commands):
        is_server = url is not None and index == len(commands) - 1
        script += [
            f'echo "@@step {index}"',
            _start_and_request(step.command, url) if is_server and url else f"{step.command}\ncode=$?",
            'echo "@@exit $code"',
            "[ $code = 0 ] || exit 1",
        ]
    stdout = run_in_sandbox(root, "\n".join(script))

    steps = _parse_steps(stdout)
    assert steps, stdout
    exit_code, output = steps[-1]
    if exit_code != 0:
        return Outcome(commands[len(steps) - 1], exit_code, output)
    assert len(steps) == len(commands), stdout
    return Outcome(None, exit_code, output)


def _parse_steps(stdout: str) -> Sequence[tuple[int, str]]:
    steps = []
    for text in re.split(r"^@@step \d+\n", stdout, flags=re.MULTILINE)[1:]:
        output, code = re.split(r"^@@exit ", text, flags=re.MULTILINE)
        steps.append((int(code), output.strip()))
    return steps


def _start_and_request(command: str, url: str) -> str:
    """Starts a server, then prints the page from `url`, or the server's log if it dies."""
    return f"""{command} > /tmp/server.log 2>&1 &
server=$!
code=
for _ in $(seq 60); do
  if curl --fail --silent --max-time 2 --output /tmp/page '{url}'; then cat /tmp/page; echo; code=0; break; fi
  if ! kill -0 $server 2>/dev/null; then wait $server; code=$?; cat /tmp/server.log; break; fi
  sleep 0.5
done
[ -n "$code" ] || {{ echo "no answer from {url}"; cat /tmp/server.log; code=99; }}"""


def line_with(text: str, pattern: str) -> str:
    match = re.search(pattern, text, re.MULTILINE)
    assert match, f"no {pattern!r} in:\n{text}"
    start = text.rfind("\n", 0, match.start()) + 1
    return text[start:].splitlines()[0].strip()


def report(fixture: FixtureAnswer, run: str, step: str, evidence: str) -> None:
    print("\nRESULT", fixture.folder, run, step, evidence, sep=" | ")


def assert_works(fixture: FixtureAnswer, root: Path, prerequisite: str, run: str) -> None:
    outcome = follow_readme(root, prerequisite)
    assert outcome.failed_step is None, outcome.output
    evidence = line_with(outcome.output, fixture.works_when)
    promised = readme_sample_output((root / "README.md").read_text())
    if promised is not None:
        assert outcome.output == promised, "the README must show the real output"
    report(fixture, run, "all README steps", evidence)


def test_good_repo_works_when_its_readme_is_followed_exactly(tmp_path: Path) -> None:
    [good] = [fixture for fixture in FIXTURES if fixture.problem is None]
    assert_works(good, fixture_repo(tmp_path, good.folder), "true", "as written: WORKS")


@each_broken_fixture
def test_broken_repo_fails_at_the_expected_step_for_the_expected_reason(
    fixture: FixtureAnswer, tmp_path: Path
) -> None:
    assert fixture.problem
    outcome = follow_readme(fixture_repo(tmp_path, fixture.folder))
    assert outcome.failed_step == fixture.problem.stuck_at, outcome.output
    error = line_with(outcome.output, fixture.problem.error)
    step = f"{outcome.failed_step.section}: {outcome.failed_step.command}"
    report(fixture, f"as written: FAILS (exit {outcome.exit_code})", step, error)


@each_broken_fixture
def test_broken_repo_works_after_its_one_fix(fixture: FixtureAnswer, tmp_path: Path) -> None:
    """One fix is enough, so there is exactly one problem."""
    assert fixture.problem
    root = fixture_repo(tmp_path, fixture.folder)
    git(root, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "x")
    readme = (root / "README.md").read_text()
    (root / "README.md").write_text(readme.replace(fixture.problem.fix.find, fixture.problem.fix.replace))
    assert git(root, "diff", "--name-only").split() == ["README.md"]
    assert_works(fixture, root, fixture.problem.prerequisite, "after fix: WORKS")


@each_fixture
def test_the_oldest_version_a_readme_promises_really_works(fixture: FixtureAnswer, tmp_path: Path) -> None:
    name, version = fixture.oldest_runtime.split("@")
    root = fixture_repo(tmp_path, fixture.folder, fixture.problem.fix if fixture.problem else None)
    label = {"node": "Node.js", "python": "Python"}[name]
    assert f"- {label} {version.removesuffix('.0.0')}" in (root / "README.md").read_text()
    prerequisite = (
        f"mise install --quiet {fixture.oldest_runtime}"
        f' && export PATH="$(mise where {fixture.oldest_runtime})/bin:$PATH"'
        f" && {name} --version | grep -F ' {version}' || {name} --version | grep -F 'v{version}'"
    )
    assert_works(fixture, root, f"{{ {prerequisite}; }}", f"on {fixture.oldest_runtime}: WORKS")


@each_fixture
def test_only_the_sample_repo_itself_reaches_the_container(fixture: FixtureAnswer, tmp_path: Path) -> None:
    root = fixture_repo(tmp_path, fixture.folder)
    stdout = run_in_sandbox(
        root, "find /work -not -type d | sort; echo @@; grep -rlis fixture /work /tmp /root"
    )
    listing, answers = stdout.split("@@\n")
    assert listing.split() == sorted(f"/work/repo/{path}" for path in git(root, "ls-files").split())
    assert answers == ""
