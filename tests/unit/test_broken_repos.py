"""Checks on the sample repos of `investigate` themselves. They run in tests/docker."""

import re
from pathlib import Path

import pytest

from tests.broken_answers import ANSWERS, BROKEN_DIR, BrokenAnswer
from tests.helpers import git
from tests.unit.test_fixtures import HINTS

SOURCE = Path(__file__).parent.parent.parent / "src"


def files() -> list[Path]:
    listing = git(BROKEN_DIR, "ls-files", "--cached", "--others", "--exclude-standard", "-z")
    return [BROKEN_DIR / name for name in sorted(listing.split("\0")) if name]


def test_every_folder_has_an_answer_and_the_other_way_round() -> None:
    folders = sorted(path.name for path in BROKEN_DIR.iterdir() if path.is_dir())
    assert folders == sorted(answer.folder for answer in ANSWERS)
    broken = [answer for answer in ANSWERS if answer.exit_code]
    assert [answer.language for answer in broken].count("python") == 3
    assert [answer.language for answer in broken].count("node") == 3


def test_nothing_inside_hints_at_what_is_wrong() -> None:
    """The word "test" is fine here: these projects have tests."""
    assert len(files()) > 20
    for path in files():
        name = str(path.relative_to(BROKEN_DIR)).encode()
        for content in (name, path.read_bytes()):
            text = re.sub(rb"\btest(s|ing)?\b", b"", content, flags=re.IGNORECASE)
            assert not (found := HINTS.search(text)), f"{path}: {found}"


@pytest.mark.parametrize("answer", ANSWERS, ids=lambda answer: answer.folder)
def test_the_engine_knows_nothing_about_a_sample_repo(answer: BrokenAnswer) -> None:
    for path in SOURCE.rglob("*.py"):
        text = path.read_text()
        assert answer.folder not in text
        assert "broken_answers" not in text
