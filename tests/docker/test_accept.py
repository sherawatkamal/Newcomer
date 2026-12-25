"""Checks of the behavior that the user gives, in real containers. No model.

The two wrong patches are those that a model wrote in the evaluation of stage 5, and that were accepted
because the failing command passed. The checks say only what the README of each project promises.
"""

import shlex
from pathlib import Path

import pytest

from tests.broken_answers import REPAIRS, broken_repo
from tests.docker.investigations import edit, verdicts, with_repairs
from tests.helpers import make_repo

HEADER = """from formmailer.message import subject
assert subject('form-data; name="a"; subject="Hello"') == "Hello"
"""
MINUTES = """const settings = JSON.parse(require("node:fs").readFileSync("config/default.json"));
require("node:assert").equal(settings.cacheSeconds, 15 * 60);
"""
FIRST_PARAMETER_ONLY = """    if len(header.split(";")) < 2:
        return "(none)"
    key, _, value = header.split(";")[1].strip().partition("=")
    return value.strip('"') if key == "subject" else "(none)"
"""
WRONG = {
    "form-mailer": [
        edit("formmailer/message.py", "import cgi\n", ""),
        edit("formmailer/message.py", REPAIRS["form-mailer"][1][1], FIRST_PARAMETER_ONLY),
    ],
    "rate-cache": [edit("config/default.json", '"cacheMinutes": 15', '"cacheSeconds": 15')],
}


@pytest.mark.parametrize(
    ("folder", "command", "check"),
    [
        ("form-mailer", "python -m unittest", f"python -c {shlex.quote(HEADER)}"),
        ("rate-cache", "node src/main.js", f"node -e {shlex.quote(MINUTES)}"),
    ],
)
def test_a_check_of_the_behavior_tells_wrong_from_right(
    tmp_path: Path, folder: str, command: str, check: str
) -> None:
    right = [edit(*one) for one in REPAIRS[folder]]
    case = with_repairs(broken_repo(tmp_path, folder), command, [WRONG[folder], right], "--accept", check)
    found = case.finish()
    wrong, good = verdicts(found)
    # The failing command alone can't tell them apart.
    assert [c.result for c in wrong.checks if c.name == "target"] == ["passed"]
    assert wrong.verdict == "rejected" and "behavior you asked for is not there" in wrong.reason
    assert good.verdict == "verified_without_regression_tests", good.reason
    assert "your check of the behavior passed" in good.reason

    # Frozen before any repair, and part of what every repair was measured against.
    kinds = [event.type for event in case.events()]
    assert kinds.index("contract_frozen") < kinds.index("repair_received")
    assert found.contract and found.contract.acceptance == (check,)
    assert found.baseline and found.baseline.acceptance[0].exit_code not in (0, None)
    assert "acceptance" in found.given
    assert wrong.contract_sha256 == good.contract_sha256 == found.contract.sha256


def test_without_the_check_the_wrong_repair_is_accepted_but_needs_review(tmp_path: Path) -> None:
    """Known, and the reason for the warning. --check doesn't help: the command never worked before."""
    check = f"node -e {shlex.quote(MINUTES)}"
    case = with_repairs(
        broken_repo(tmp_path, "rate-cache"), "node src/main.js", [WRONG["rate-cache"]], "--check", check
    )
    (result,) = verdicts(case.finish())
    assert result.verdict == "verified_without_regression_tests"
    assert "the patch may still be wrong: review it" in " ".join(case.stdout.split())


def test_a_repair_can_not_change_the_check(tmp_path: Path) -> None:
    files = {
        "app.js": "console.log(total(2));\n",
        "expected.js": "if (require('fs').readFileSync('app.js', 'utf8').includes('2')) process.exit(1);\n",
        "package.json": '{"name": "app", "version": "1.0.0"}\n',
    }
    works = edit("app.js", "total(2)", "2")
    cheats = edit("expected.js", "process.exit(1)", "process.exit(0)")
    case = with_repairs(
        make_repo(tmp_path / "repo", files), "node app.js", [[works, cheats], [works]],
        "--accept", "node expected.js",
    )  # fmt: skip
    cheated, honest = verdicts(case.finish())
    assert cheated.verdict == honest.verdict == "rejected"
    assert [violation.path for violation in cheated.violations] == ["expected.js"]
    assert "behavior you asked for is not there" in honest.reason
