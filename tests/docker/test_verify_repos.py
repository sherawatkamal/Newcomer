"""The known repairs of the six sample repos, all checked by the same engine. No model."""

import hashlib
from pathlib import Path

import pytest

from newcomer.redact import redact
from tests.broken_answers import ANSWERS, REPAIRS, broken_repo
from tests.docker.investigations import edit, outcome, verdicts, with_repairs
from tests.helpers import git

KEPT = {"split-bill": 2}
"""Tests that passed before. In the others nothing could: they have no tests, or none could start."""


@pytest.mark.parametrize("folder", REPAIRS)
def test_the_known_repair_is_verified_from_scratch(tmp_path: Path, folder: str) -> None:
    answer = next(answer for answer in ANSWERS if answer.folder == folder)
    repo = broken_repo(tmp_path, folder)
    before = git(repo, "status", "--porcelain"), git(repo, "diff")
    case = with_repairs(repo, answer.command, [[edit(*one) for one in REPAIRS[folder]]])
    found = case.finish()
    assert outcome(found) == "reproduced"
    (result,) = verdicts(found)
    if folder in KEPT:
        assert (result.verdict, case.code) == ("verified", 0), result.reason
        assert result.suites[0].before.counts.passed == KEPT[folder]
        assert result.suites[0].now_passing
    else:
        assert (result.verdict, case.code) == ("verified_without_regression_tests", 3), result.reason

    # The patch on disk is the one that was applied, and Git accepts it in the user's own copy.
    (state,) = found.repairs
    assert state.patch
    patch = tmp_path / "patches" / state.patch.file
    content = patch.read_bytes()
    assert hashlib.sha256(content).hexdigest() == state.patch.sha256 == result.patch_sha256
    assert patch.stat().st_mode & 0o777 == 0o600 and patch.parent.stat().st_mode & 0o777 == 0o700
    assert (git(repo, "status", "--porcelain"), git(repo, "diff")) == before
    git(repo, "apply", str(patch))
    for path, _, new in REPAIRS[folder]:
        assert new in (repo / path).read_text()
    assert str(patch) in case.stdout and redact(case.stdout) == case.stdout
    print(case.stdout, content.decode())
