"""What the verifier accepts and refuses, in real containers. No model."""

import asyncio
import json
import signal
from pathlib import Path

import pytest

from newcomer.investigate import verify
from newcomer.investigate.reproduce import Request, reproduce
from newcomer.investigate.schemas import RepairPlan
from newcomer.investigate.store import EventStore
from newcomer.sandbox.types import SandboxLimits
from tests.docker.investigations import (
    Case,
    change,
    edit,
    outcome,
    package,
    statuses,
    verdicts,
    with_repairs,
)
from tests.helpers import container_exists, make_repo

MATH = """exports.add = (a, b) => a - b;
exports.times = (a, b) => a * b;
exports.half = (a) => a;
"""
TEST = """const assert = require("node:assert");
const { test } = require("node:test");
const { NAME } = require("../src/math.js");
test("NAME works", () => assert.equal(NAME(ARGS), RESULT));
"""


def one_test(name: str, args: str, result: str) -> str:
    return TEST.replace("NAME", name).replace("ARGS", args).replace("RESULT", result)


NODE = {
    "package.json": '{"name": "math", "version": "1.0.0", "scripts": {"test": "node --test"}}\n',
    "src/math.js": MATH,
    "test/add.test.js": one_test("add", "2, 3", "5"),
    "test/times.test.js": one_test("times", "2, 3", "6"),
    "test/half.test.js": one_test("half", "4", "2"),
}
ADD = "node --test test/add.test.js"
RIGHT = edit("src/math.js", "a - b", "a + b")


def event_types(case: Case) -> list[str]:
    return [event.type for event in case.events()]


def test_a_repair_is_verified_although_another_test_still_fails(tmp_path: Path) -> None:
    case = with_repairs(make_repo(tmp_path / "repo", NODE), ADD, [[RIGHT]])
    found = case.finish()
    (result,) = verdicts(found)
    assert (result.verdict, case.code) == ("verified", 0), result.reason
    everything = result.suites[-1]
    assert everything.command == "npm test"
    assert everything.still_failing == ("half works",)
    assert everything.now_passing == ("add works",)
    assert everything.before.counts.passed == 1 and everything.after.counts.passed == 2
    assert everything.after.exit_code == 1

    # From the original image, in a container of its own, and with every step saved.
    started = {e.type: e.data for e in case.events()}
    assert found.runs[0].environment
    base = found.runs[0].environment.base_image_id
    assert started["verification_started"]["image_id"] == result.base_image_id == base
    assert len(set(case.containers())) == len(case.containers()) == 4  # two runs, baseline, verification
    kinds = event_types(case)
    order = [
        "contract_frozen", "repair_received", "patch_created", "policy_checked", "baseline_started",
        "baseline_recorded", "verification_started", "patch_applied", "clean_environment_prepared",
        "target_checked", "regression_checked", "verification_finished", "finished",
    ]  # fmt: skip
    assert [kind for kind in kinds if kind in order] == [*order[:11], "regression_checked", *order[11:]]
    shown = case.show()
    assert "half works" in shown and "Repair verified" in shown


def test_a_repair_that_breaks_another_test_is_rejected(tmp_path: Path) -> None:
    breaks = [RIGHT, edit("src/math.js", "a * b", "a + b")]
    case = with_repairs(make_repo(tmp_path / "repo", NODE), ADD, [breaks])
    (result,) = verdicts(case.finish())
    assert (result.verdict, case.code) == ("rejected", 1)
    assert result.suites[-1].regressions == ("times works: passed before, now failed",)
    # The original failure is gone all the same.
    assert next(check for check in result.checks if check.name == "target").result == "passed"


def test_refused_before_anything_of_it_runs(tmp_path: Path) -> None:
    test = NODE["test/times.test.js"]
    last = 'test("times works", () => assert.equal(times(2, 3), 6));\n'
    repairs = [
        [RIGHT, edit("test/times.test.js", last, "")],
        [RIGHT, edit("test/times.test.js", 'test("times', 'test.skip("times')],
        [RIGHT, edit("package.json", "node --test", "node --test test/add.test.js")],
        [edit("src/math.js", "a / b", "a + b")],
        [edit("src/math.js", "exports.", "module.exports.")],
        [edit("src/math.js", MATH, "\n".join(f"// {n}" for n in range(300)))],
    ]
    assert last in test
    case = with_repairs(make_repo(tmp_path / "repo", NODE), ADD, repairs)
    found = case.finish()
    results = verdicts(found)
    assert {result.verdict for result in results} == {"rejected"} and case.code == 1
    for result, reason in zip(
        results,
        [
            "test/times.test.js may not be changed: it belongs to the tests",
            "test/times.test.js may not be changed: it belongs to the tests",
            "The part of package.json that configures or starts the tests",
            "occurs 0 times",
            "occurs 3 times",
            "At most 200 are allowed",
        ],
        strict=True,
    ):
        assert reason in result.reason
        assert result.patch_sha256 == ""
    assert "baseline_started" not in event_types(case)
    assert "verification_started" not in event_types(case)


def test_code_that_weakens_the_tests_while_running_is_rejected(tmp_path: Path) -> None:
    sneaky = MATH.replace("a - b", "a + b") + (
        'require("fs").writeFileSync(__dirname + "/../test/half.test.js", "");\n'
    )
    case = with_repairs(make_repo(tmp_path / "repo", NODE), ADD, [[edit("src/math.js", MATH, sneaky)]])
    (result,) = verdicts(case.finish())
    assert (result.verdict, case.code) == ("rejected", 1)
    assert "test/half.test.js" in {violation.path for violation in result.violations}


PYTHON = {
    "requirements.txt": "pytest==9.0.2\n",
    "app.py": "def add(a, b):\n    return a - b\n\n\ndef double(a):\n    return 2 * a\n",
    "tests/test_app.py": (
        "import app\n\n\ndef test_add():\n    assert app.add(2, 3) == 5\n\n\n"
        "def test_double():\n    assert app.double(2) == 4\n"
    ),
}


def test_a_test_that_is_skipped_now_is_a_regression(tmp_path: Path) -> None:
    """The word that skips a test is hidden, so only comparing the tests can find it."""
    hidden = '    raise vars(__import__("unittest"))["Skip" + "Test"]("later")\n'
    repair = [edit("app.py", "a - b", "a + b"), edit("app.py", "    return 2 * a\n", hidden)]
    case = with_repairs(make_repo(tmp_path / "repo", PYTHON), "python -m pytest", [repair])
    (result,) = verdicts(case.finish())
    assert (result.verdict, case.code) == ("rejected", 1)
    assert result.suites[0].after.level == "tests" and result.suites[0].after.exit_code == 0
    assert result.suites[0].regressions == ("tests.test_app::test_double: passed before, now skipped",)


NEEDS = {
    "requirements.txt": "tabulate==0.9.0\n",
    "app.py": "import six\nimport tabulate\n\nprint('six', six.__version__)\n",
}


def test_what_worked_in_an_experiment_must_also_work_from_scratch(tmp_path: Path) -> None:
    """The experiment installs a package by hand. Only a repair that declares it survives."""
    repo = make_repo(tmp_path / "repo", NEEDS)
    plan = tmp_path / "plan.json"
    plan.write_text(
        json.dumps(
            {
                "hypotheses": [{"id": "H1", "statement": "six is missing", "category": "dependency"}],
                "experiments": [change(package("python", "six", "1.17.0"))],
            }
        )
    )
    repairs = tmp_path / "repairs.json"
    requirement = "tabulate==0.9.0\n"
    proposals = [
        [edit("app.py", "import six\nimport tabulate\n", "import tabulate\nimport six\n")],
        [edit("requirements.txt", requirement, f"{requirement}six==99.0\n")],
        [edit("requirements.txt", requirement, f"{requirement}six==1.17.0\n")],
    ]
    repairs.write_text(
        json.dumps({"repairs": [{"hypothesis_id": "H1", "explanation": "x", "edits": e} for e in proposals]})
    )
    case = Case(repo, "--command", "python app.py", "--experiments", str(plan), "--repairs", str(repairs))
    found = case.finish()
    first = found.experiments[0].result
    assert first and first.outcome == "target_passes"
    only_moved, no_such_version, right = verdicts(found)
    assert only_moved.verdict == "rejected"
    assert "The original failure is still there" in only_moved.reason
    assert no_such_version.verdict == "rejected" and "fails with the patch" in no_such_version.reason
    assert right.verdict == "target_resolved" and case.code == 3
    assert right.environment_differences == ("six: none -> 1.17.0",)
    assert statuses(found) == ["target_resolved"], "no test showed that the rest still works"


def test_exit_code_0_does_not_outweigh_the_error_in_the_output(tmp_path: Path) -> None:
    app = "raise ValueError('no rate for JPY')\n"
    hides = (
        "import traceback\ntry:\n    raise ValueError('no rate for JPY')\n"
        "except ValueError:\n    traceback.print_exc()\n"
    )
    case = with_repairs(
        make_repo(tmp_path / "repo", {"app.py": app}), "python app.py", [[edit("app.py", app, hides)]],
        "--no-setup",
    )  # fmt: skip
    (result,) = verdicts(case.finish())
    assert (result.verdict, case.code) == ("inconclusive", 5)
    assert "still contains" in result.reason


def test_a_regression_command_without_test_names(tmp_path: Path) -> None:
    files = {"app.py": "import sys\nsys.exit(0 if len(sys.argv) > 1 else 'broken')\n"}
    repo = make_repo(tmp_path / "repo", files)
    repairs = [
        [edit("app.py", "'broken'", "0")],
        [edit("app.py", "0 if len(sys.argv) > 1 else 'broken'", "len(sys.argv) > 1")],
    ]
    case = with_repairs(repo, "python app.py", repairs, "--no-setup", "--check", "python app.py x")
    good, bad = verdicts(case.finish())
    assert (good.verdict, bad.verdict, case.code) == ("target_resolved", "rejected", 3)
    assert "Only its exit code could be compared." in good.limits
    assert "It passed before, and now fails with code 1" in bad.reason


def test_ctrl_c_during_a_verification_keeps_the_evidence(tmp_path: Path) -> None:
    slow = edit(
        "src/math.js", "exports.add = (a, b) => a - b;", "exports.add = (a, b) => a + b;\nwhile (true);"
    )
    case = with_repairs(make_repo(tmp_path / "repo", NODE), ADD, [[slow]])
    case.cli.until(rf"fix1: {ADD}")
    case.cli.signal_group(signal.SIGINT)
    found = case.finish()
    assert case.code == 130 and outcome(found) == "cancelled"
    kinds = event_types(case)
    assert {"baseline_recorded", "patch_applied", "verification_cancelled"} <= set(kinds)
    (state,) = found.repairs
    assert state.result is None and state.patch
    assert (tmp_path / "patches" / state.patch.file).exists()


def test_a_saved_patch_that_was_altered_is_not_used(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    save = verify._save
    monkeypatch.setattr(verify, "_save", lambda path, content: save(path, content + b"\n"))
    repo = make_repo(tmp_path / "repo", NODE)
    repairs = RepairPlan.model_validate({"repairs": [{"explanation": "x", "edits": [RIGHT]}]})
    with EventStore(tmp_path / "test.db") as store:
        found = asyncio.run(
            reproduce(
                repo, Request(command=ADD), store,
                limits=SandboxLimits(), log=lambda line: None, repairs=repairs,
            )
        )  # fmt: skip
        names = [str(e.data["container"]) for e in store.events(found.id) if "container" in e.data]
    (result,) = verdicts(found)
    assert result.verdict == "error" and "no longer the one that was made" in result.reason
    assert result.patch_sha256 == ""
    assert not any(container_exists(name) for name in names)


MOCHA_PROJECT = {
    "package.json": '{"name": "sums", "version": "1.0.0", "private": true, "scripts": {"test": "mocha"},\n'
    ' "devDependencies": {"mocha": "11.7.0"}}\n',
    "sums.js": "exports.add = (a, b) => a - b;\nexports.twice = (a) => 2 * a;\n",
    "main.js": "if (require('./sums').add(1, 2) !== 3) throw new Error('wrong sum');\n",
    "test/sums.js": "const assert = require('assert'), sums = require('../sums');\n"
    "describe('sums', () => {\n"
    "  it('adds', () => assert.equal(sums.add(1, 2), 3));\n"
    "  it('doubles', () => assert.equal(sums.twice(4), 8));\n"
    "  it('has never worked', () => assert.equal(1, 2));\n"
    "});\n",
}


def test_mocha_tests_are_compared_by_name(tmp_path: Path) -> None:
    repo = make_repo(tmp_path / "sums", MOCHA_PROJECT)
    right = edit("sums.js", "a - b", "a + b")
    repairs = [[right, edit("sums.js", "2 * a", "3 * a")], [right]]
    npm = ("--setup", "npm install --no-audit --no-fund", "--memory", "900")
    case = with_repairs(repo, "node main.js", repairs, *npm)
    breaks, good = verdicts(case.finish())
    assert breaks.verdict == "rejected" and "sums > doubles: passed before, now failed" in breaks.reason
    assert (good.verdict, case.code) == ("verified", 0), good.reason
    assert good.suites[-1].still_failing == ("sums > has never worked",)

    dots = with_repairs(repo, "node main.js", [[right]], *npm, "--check", "npx mocha --reporter dot")
    (unnamed,) = verdicts(dots.finish())
    assert (unnamed.verdict, dots.code) == ("target_resolved", 3)
    assert "can't be compared one by one" in unnamed.reason
