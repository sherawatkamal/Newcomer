import json
import re
from pathlib import Path

import pytest

from newcomer.repo.snapshot import read_entries, snapshot_repo
from tests.fixture_answers import FIXTURES, FixtureAnswer
from tests.fixture_repos import FIXTURES_DIR, fixture_files, fixture_repo, readme_commands

HINTS = re.compile(
    rb"first-?run|newcomer|fixture|broken|\bbugs?\b|\btest(s|ing)?\b|wrong|missing|undocumented|deliberate"
    rb"|intentional|on purpose|\bfix(ed|me)?\b|\btodo\b|\bhack\b|expected|\bstuck\b",
    re.IGNORECASE,
)

each_fixture = pytest.mark.parametrize("fixture", FIXTURES, ids=lambda fixture: fixture.folder)


def test_every_sample_repo_has_an_answer_and_the_other_way_round() -> None:
    folders = sorted(path.name for path in FIXTURES_DIR.iterdir() if path.is_dir())
    assert folders == sorted(fixture.folder for fixture in FIXTURES)


def test_nothing_inside_a_sample_repo_hints_that_it_is_a_test() -> None:
    files = fixture_files()
    assert len(files) > 20
    for path in files:
        name = str(path.relative_to(FIXTURES_DIR)).encode()
        for where, content in (("name", name), ("content", path.read_bytes())):
            assert not (found := HINTS.search(content)), f"{path} ({where}): {found}"


def test_the_hint_check_catches_a_hint() -> None:
    for hint in (b"# TODO: broken", b"a FirstRun fixture", b"env var is undocumented", b"npm test"):
        assert HINTS.search(hint)


@each_fixture
def test_dependency_versions_are_pinned(fixture: FixtureAnswer) -> None:
    root = FIXTURES_DIR / fixture.folder
    if fixture.language == "Node":
        versions = json.loads((root / "package.json").read_text())["dependencies"].values()
        assert versions and all(re.fullmatch(r"\d+\.\d+\.\d+", version) for version in versions)
        assert (root / "package-lock.json").exists()
    elif (root / "requirements.txt").exists():
        for line in (root / "requirements.txt").read_text().splitlines():
            assert re.fullmatch(r"[\w-]+==[\d.]+", line)
    else:
        assert re.search(r'requires = \["[\w-]+==[\d.]+"\]', (root / "pyproject.toml").read_text())


@each_fixture
def test_the_step_where_a_repo_gets_stuck_is_a_command_in_its_readme(fixture: FixtureAnswer) -> None:
    if fixture.problem:
        readme = (FIXTURES_DIR / fixture.folder / "README.md").read_text()
        assert fixture.problem.stuck_at in readme_commands(readme)


@each_fixture
def test_answers_are_stored_outside_and_not_copied(fixture: FixtureAnswer, tmp_path: Path) -> None:
    root = fixture_repo(tmp_path, fixture.folder)
    copied = {entry.path for entry in read_entries(snapshot_repo(root))}
    prefix = FIXTURES_DIR / fixture.folder
    assert copied == {str(p.relative_to(prefix)) for p in fixture_files() if p.is_relative_to(prefix)}
    assert not any("answer" in path for path in copied)
    if fixture.problem:
        assert all(fixture.problem.summary.encode() not in (root / path).read_bytes() for path in copied)
