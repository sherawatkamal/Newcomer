"""The sample repos of `investigate`, in real containers. No model."""

import hashlib
from pathlib import Path

import pytest

from tests.broken_answers import ANSWERS, BrokenAnswer, broken_repo
from tests.docker.investigations import Case, outcome


def contents(root: Path) -> dict[str, str]:
    return {
        str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


@pytest.mark.parametrize("answer", ANSWERS, ids=lambda answer: answer.folder)
def test_sample_repo(answer: BrokenAnswer, tmp_path: Path) -> None:
    root = broken_repo(tmp_path, answer.folder)
    before = contents(root)
    case = Case(root, "--command", answer.command)
    found = case.finish()
    print(case.stdout)

    assert contents(root) == before, "the user's repo must not change"
    assert len({run.container for run in found.runs}) == 2
    for run in found.runs:
        assert run.environment and run.environment.runtimes[answer.language]
        assert run.executions[-1].exit_code == answer.exit_code
    if not answer.exit_code:
        assert (case.code, outcome(found), found.comparison) == (5, "not_reproduced", None)
        assert "Python 3.12." in case.stdout  # what .python-version asks for
        return

    assert (case.code, outcome(found)) == (1, "reproduced")
    assert found.comparison and found.comparison.result == "same"
    for run in found.runs:
        assert run.fingerprint and run.fingerprint.kind == answer.kind
        (failure,) = run.fingerprint.failures
        assert (failure.test, failure.error_type) == (answer.test, answer.error_type)
        assert failure.message.startswith(answer.message)
        # The evidence is really in the saved output.
        lines = case.output(run, "target").split("\n")
        evidence = failure.evidence
        assert evidence.text.split("\n")[0] == lines[evidence.first_line - 1]
        assert answer.message.split("\n")[-1] in "\n".join(lines)
