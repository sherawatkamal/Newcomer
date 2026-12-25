"""Every other way an investigation can end, in real containers. No model."""

import signal
from pathlib import Path

import pytest

from tests.broken_answers import broken_repo
from tests.docker.investigations import Case, outcome
from tests.helpers import container_exists, docker, make_repo


def investigate(tmp_path: Path, script: str, *args: str) -> Case:
    root = make_repo(tmp_path / "repo", {"main.py": script})
    return Case(root, "--command", "python main.py", *args)


def test_a_setup_failure_is_not_the_target_failure_even_with_the_same_error(tmp_path: Path) -> None:
    error = "No module named 'dateutil'"
    root = broken_repo(tmp_path, "trail-log")
    command = ["--command", "python trail_log.py hikes.csv", "--expect", error]
    case = Case(root, *command, "--setup", "python -c 'import dateutil'")
    found = case.finish()
    assert (case.code, outcome(found)) == (5, "setup_failed")
    for run in found.runs:
        assert error in case.output(run, "setup1")
        assert run.fingerprint is None
        assert [execution.role for execution in run.executions] == ["setup"]
    assert "python trail_log.py" not in [event.data.get("command") for event in case.events()]


def test_another_error_than_the_expected_one(tmp_path: Path) -> None:
    case = investigate(tmp_path, "{}['size']", "--expect", "KeyError: 'color'")
    found = case.finish()
    assert (case.code, outcome(found)) == (5, "different_failure")
    assert found.comparison and found.comparison.result == "same"


def test_a_command_that_takes_too_long(tmp_path: Path) -> None:
    script = "import time\nprint('waiting', flush=True)\ntime.sleep(600)\n"
    case = investigate(tmp_path, script, "--timeout", "3")
    found = case.finish()
    assert (case.code, outcome(found)) == (5, "timed_out")
    assert all("waiting" in case.output(run, "target") for run in found.runs)


def test_a_setup_that_takes_too_long(tmp_path: Path) -> None:
    case = investigate(tmp_path, "", "--setup", "sleep 600", "--timeout", "3")
    assert outcome(case.finish()) == "setup_failed"
    assert "took too long" in case.stdout


def test_two_different_failures_are_unstable_and_not_flaky(tmp_path: Path) -> None:
    script = "import random\nraise ValueError(f'total is {random.SystemRandom().getrandbits(60)}')\n"
    case = investigate(tmp_path, script)
    found = case.finish()
    assert (case.code, outcome(found)) == (5, "unstable")
    assert found.comparison and found.comparison.result == "different"
    assert "flaky" not in case.stdout.lower()


@pytest.mark.parametrize(
    ("expected", "code", "ending"),
    [([], 5, "inconclusive"), (["--expect", "lost job"], 1, "reproduced")],
)
def test_failures_that_may_be_the_same(tmp_path: Path, expected: list[str], code: int, ending: str) -> None:
    case = investigate(tmp_path, "import uuid\nraise ValueError(f'lost job {uuid.uuid4()}')\n", *expected)
    found = case.finish()
    assert (case.code, outcome(found)) == (code, ending)
    assert found.comparison and found.comparison.result == "uncertain"


def test_a_program_that_is_not_there(tmp_path: Path) -> None:
    root = make_repo(tmp_path / "repo", {"main.py": ""})
    case = Case(root, "--command", "terraform plan")
    assert outcome(case.finish()) == "blocked"
    assert case.code == 4


@pytest.mark.parametrize(
    ("script", "limit"),
    [
        ("x = b'x' * 2_000_000_000\n", ["--memory", "256"]),
        (
            "with open('big', 'wb') as f:\n    while True:\n        f.write(bytes(1_000_000))\n",
            ["--disk", "200"],
        ),
    ],
)
def test_a_limit_of_ours_is_not_the_target_failure(tmp_path: Path, script: str, limit: list[str]) -> None:
    case = investigate(tmp_path, script, *limit)
    found = case.finish()
    assert (case.code, outcome(found)) == (5, "inconclusive")
    assert {run.status for run in found.runs} == {"resource_limit"}


def test_output_that_was_cut_is_never_called_the_same(tmp_path: Path) -> None:
    script = "for n in range(60_000):\n    print('a line of output', n)\nraise ValueError('end')\n"
    found = investigate(tmp_path, script).finish()
    assert outcome(found) == "inconclusive"
    assert all(run.fingerprint and run.fingerprint.truncated for run in found.runs)


def test_a_container_that_disappears_is_an_error_of_ours(tmp_path: Path) -> None:
    case = investigate(tmp_path, "import time\ntime.sleep(600)\n")
    case.cli.until(r"Run 1: python main.py")
    docker("rm", "--force", case.cli.until(r"Run 1: container (\S+) started")[1])
    # The other run doesn't have to wait for its own time limit.
    case.cli.until(r"Run 1: container error")
    docker("rm", "--force", case.cli.until(r"Run 2: container (\S+) started")[1])
    found = case.finish()
    assert (case.code, outcome(found)) == (2, "error")


def test_ctrl_c_keeps_the_events_and_removes_the_containers(tmp_path: Path) -> None:
    case = investigate(tmp_path, "import time\ntime.sleep(600)\n", "--setup", "echo ready-to-go")
    case.cli.until(r"Run 1: python main.py")
    case.cli.until(r"Run 2: python main.py")
    names = case.containers()
    assert len(names) == 2
    assert all(container_exists(name) for name in names)
    case.cli.signal_group(signal.SIGINT)
    found = case.finish()  # also checks that the containers are gone
    assert (case.code, outcome(found)) == (130, "cancelled")
    assert [run.status for run in found.runs] == ["unfinished", "unfinished"]
    for run in found.runs:
        assert "ready-to-go" in case.output(run, "setup1")
        assert run.environment


def test_kill_9_keeps_the_events(tmp_path: Path) -> None:
    case = investigate(tmp_path, "import time\ntime.sleep(600)\n", "--setup", "echo ready-to-go")
    case.cli.until(r"Run 1: python main.py")
    case.cli.until(r"Run 2: python main.py")
    names = case.containers()
    try:
        case.cli.signal_group(signal.SIGKILL)
        case.cli.finish()
        found = case.read()
        assert found.conclusion is None
        assert [run.status for run in found.runs] == ["unfinished", "unfinished"]
        assert "ready-to-go" in case.output(found.runs[0], "setup1")
        shown = case.show()
        assert "unfinished" in shown.lower() or "not finish" in shown.lower()
    finally:
        # Nothing could clean up. They would expire on their own, but only later.
        docker("rm", "--force", *names)
