"""How experiments are kept apart, limited, checked and stopped, in real containers. No model."""

import signal
import subprocess
from collections.abc import Sequence
from itertools import pairwise
from pathlib import Path
from typing import Any

import pytest

from newcomer.investigate.schemas import Investigation
from tests.docker.investigations import (
    Case,
    change,
    edit,
    look,
    outcome,
    outcomes,
    package,
    results,
    statuses,
    variable,
    with_experiments,
)
from tests.helpers import container_exists, docker, make_repo

APP = """import os, pathlib, shutil, sys, time

mode = os.environ.get("MODE", "")
settings = pathlib.Path("settings.txt").read_text().strip()
tests = pathlib.Path("tests")
if mode == "slow":
    time.sleep(600)
if mode == "memory":
    x = b"x" * 3_000_000_000
if mode == "weaken":
    (tests / "test_app.py").write_text("")
if mode == "swap":
    shutil.move(tests, "/tmp/tests")
    tests.symlink_to("/tmp/tests")
if mode == "restore":
    before = (tests / "test_app.py").read_text()
    (tests / "test_app.py").write_text("")
if settings == "right" or mode in ("weaken", "swap", "good"):
    print("fine")
    sys.exit()
raise ValueError(f"unusable settings: {settings}{mode}")
"""
FILES = {"app.py": APP, "settings.txt": "wrong\n", "tests/test_app.py": "def test_it():\n    assert True\n"}
RIGHT = edit("settings.txt", "wrong", "right")


def investigate(tmp_path: Path, experiments: Sequence[object], *args: str) -> Case:
    root = make_repo(tmp_path / "repo", FILES)
    return with_experiments(root, "python app.py", experiments, "--memory", "900", *args)


def mode(value: str, of: str = "H1") -> object:
    return change(variable("MODE", value), of=of)


def image_exists(name: str) -> bool:
    return docker("image", "ls", "--quiet", name) != ""


def seconds_in_container(case: Case, found: Investigation) -> list[tuple[int, int]]:
    """When each experiment's command began and ended, by the clock of the machine they all run on."""
    spans = []
    for state in found.experiments:
        first, last = case.output_of(state.executions[-1].id).split()
        spans.append((int(first), int(last)))
    return sorted(spans)


CLOCK = "date +%s%N; sleep 2; date +%s%N"


def test_two_experiments_really_run_at_the_same_time(tmp_path: Path) -> None:
    looks: list[object] = [look(f"{CLOCK} # {n}", exit_code=0) for n in range(4)]
    case = investigate(tmp_path, looks)
    found = case.finish()
    assert outcomes(found) == ["observed"] * 4
    spans = seconds_in_container(case, found)
    print([[(t - spans[0][0]) / 1e9 for t in span] for span in spans])
    shared = min(spans[0][1], spans[1][1]) - spans[1][0]
    assert shared > 1e9, "the first two commands must overlap for more than a second"
    # And never more than two.
    for start, _ in spans:
        assert sum(one <= start < other for one, other in spans) <= 2
    assert results(found)[3].timing.queue_seconds > 1.5


def too_much_for_two() -> str:
    """Megabytes that Docker has for one container, but not for two at once, which share 65%."""
    return str(int(docker("info", "--format", "{{.MemTotal}}")) // 2**20 * 2 // 5)


@pytest.mark.parametrize("reason", ["asked", "memory"])
def test_one_after_the_other_if_asked_or_if_memory_is_short(tmp_path: Path, reason: str) -> None:
    args = ["--at-once", "1"] if reason == "asked" else ["--memory", too_much_for_two()]
    looks: list[object] = [look(f"{CLOCK} # {n}", exit_code=0) for n in range(2)]
    case = investigate(tmp_path, looks, *args)
    found = case.finish()
    assert outcomes(found) == ["observed"] * 2
    for (_, end), (start, _) in pairwise(seconds_in_container(case, found)):
        assert start > end
    planned = next(event for event in case.events() if event.type == "experiments_planned")
    assert planned.data["containers_at_once"] == 1


def test_experiments_start_equal_and_do_not_see_each_other(tmp_path: Path) -> None:
    show = "cat settings.txt; echo mode=$MODE; ls /tmp/note 2>&1; echo mine > /tmp/note; sleep 2; ls app.py"
    experiments = [
        change(RIGHT, variable("MODE", "one")),
        change(edit("settings.txt", "wrong", "other"), variable("MODE", "two"), of="H2"),
        look(show, contains="wrong\nmode=\n", lacks="mine"),
        look(f"{show} # again", contains="No such file"),
    ]
    case = investigate(tmp_path, experiments)
    found = case.finish()
    assert outcomes(found) == ["target_passes", "different_failure", "observed", "observed"]
    assert [result.prediction for result in results(found)] == ["met", "undecided", "met", "met"]
    assert "unusable settings: othertwo" in case.output_of("exp2-target")
    assert found.experiments[0].applied == ("edited settings.txt", "set MODE")
    assert results(found)[0].changed_files == ("settings.txt",)
    assert statuses(found) == ["intervention_validated", "proposed"]


def test_an_observation_can_see_what_changes_do(tmp_path: Path) -> None:
    def after(command: str, *changes: object, **expectation: Any) -> dict[str, Any]:
        seen = look(command, **expectation)
        return {**seen, "action": {**seen["action"], "changes": changes}}

    show = "cat settings.txt; echo mode=$MODE"
    experiments = [
        after(show, RIGHT, variable("MODE", "one"), contains="right\nmode=one\n"),
        look(show, contains="wrong\nmode=\n"),
        after("cat app.py", edit("tests/test_app.py", "True", "1"), exit_code=0),
        after("echo x >> settings.txt", RIGHT, exit_code=0),
    ]
    found = investigate(tmp_path, experiments).finish()
    assert outcomes(found) == ["observed", "observed", "invalid", "invalid"]
    assert [result.prediction for result in results(found)[:2]] == ["met", "met"]
    assert statuses(found) == ["supported", "proposed"], "looking never proves a cause"


def test_changes_of_protected_files_make_an_experiment_invalid(tmp_path: Path) -> None:
    experiments = [
        change(edit("tests/test_app.py", "True", "1")),
        mode("weaken"),
        mode("swap"),
        look("echo > tests/test_app.py; echo done", contains="done"),
        look("echo x >> settings.txt", exit_code=0),
        look("cp app.py conftest.py", exit_code=0),
        change(variable("PATH", "/tmp")),
        change(edit("app.py", "sys.exit()", "sys.exit(0)"), variable("MODE", "good"), of="H2"),
    ]
    case = investigate(tmp_path, experiments)
    found = case.finish()
    assert outcomes(found) == ["invalid"] * 7 + ["target_passes"]
    # The failing command "passed" in these two, and still it counts for nothing.
    assert [state.executions[-1].exit_code for state in found.experiments[1:3]] == [0, 0]
    assert statuses(found) == ["proposed", "intervention_validated"]
    done = results(found)
    assert all(result.violations and result.prediction == "undecided" for result in done[:7])
    assert not found.experiments[0].container, "refused before a container was used"
    assert "was replaced" in done[2].reason
    assert "invalid" in case.stdout


def test_what_can_not_decide_anything(tmp_path: Path) -> None:
    experiments = [
        mode("slow"),
        mode("memory"),
        change(edit("settings.txt", "nowhere", "x")),
        change(package("python", "six", "0.0.0.1")),
        look("sleep 600", exit_code=0),
        look("no-such-program", contains="x"),
    ]
    case = investigate(tmp_path, experiments, "--timeout", "4", "--experiment-timeout", "15")
    found = case.finish()
    assert outcomes(found) == [
        "timed_out", "resource_limit", "not_applied", "not_applied", "timed_out", "insufficient_evidence",
    ]  # fmt: skip
    assert statuses(found) == ["proposed", "proposed"]
    assert "occurs 0 times" in results(found)[2].reason
    # What was seen before it stopped is still there.
    assert found.experiments[0].applied == ("set MODE",)


def test_a_container_that_disappears_does_not_stop_the_other(tmp_path: Path) -> None:
    case = investigate(tmp_path, [mode("slow"), look("sleep 6; echo done", of="H2", contains="done")])
    case.cli.until(r"exp1: python app.py")
    state = next(state for state in case.read().experiments if state.experiment.id == "exp1")
    docker("rm", "--force", state.container)
    found = case.finish()
    assert outcomes(found) == ["infrastructure_error", "observed"]
    assert found.experiments[0].applied == ("set MODE",)
    assert statuses(found) == ["proposed", "supported"]


def test_ctrl_c_while_two_experiments_are_active(tmp_path: Path) -> None:
    case = investigate(tmp_path, [mode("slow"), look("echo hello; sleep 600", exit_code=0), mode("good")])
    case.cli.until(r"exp1: python app.py")
    case.cli.until(r"exp2: echo hello")
    names, image = case.containers()[-2:], case.image()
    assert all(container_exists(name) for name in names)
    assert image_exists(image)
    case.cli.signal_group(signal.SIGINT)
    found = case.finish()  # also checks that all containers are gone
    assert not image_exists(image)
    assert (case.code, outcome(found)) == (130, "cancelled")
    assert outcomes(found) == ["cancelled"] * 3
    assert found.experiments[0].applied == ("set MODE",)
    assert found.experiments[2].container == "", "the third was still waiting"
    assert [event.type for event in case.events()].count("experiment_cancelled") == 3


def test_kill_9_keeps_what_was_recorded(tmp_path: Path) -> None:
    case = investigate(tmp_path, [mode("slow"), look("sleep 600", exit_code=0)])
    case.cli.until(r"exp1: python app.py")
    case.cli.until(r"exp2: sleep 600")
    names, image = case.containers()[-2:], case.image()
    try:
        case.cli.signal_group(signal.SIGKILL)
        case.cli.finish()
        found = case.read()
        assert [state.result for state in found.experiments] == [None, None]
        assert found.experiments[0].applied == ("set MODE",)
        assert "unfinished" in case.show()
    finally:
        # Nothing could clean up. They would expire on their own, but only later.
        docker("rm", "--force", *names)
        subprocess.run(["docker", "image", "rm", image], check=True, capture_output=True)


def test_budgets(tmp_path: Path) -> None:
    experiments = [mode("a"), look("sleep 600", of="H2", exit_code=0), mode("b"), mode("good")]
    case = investigate(tmp_path, experiments, "--max-experiments", "2", "--max-minutes", "0.75")
    found = case.finish()
    assert outcomes(found) == [
        "different_failure",
        "budget_exhausted",
        "different_failure",
        "budget_exhausted",
    ]
    assert "45 s" in results(found)[1].reason
    assert "All 2 experiments" in results(found)[3].reason
    assert not image_exists(case.image())


def test_experiments_need_a_reproduced_failure(tmp_path: Path) -> None:
    root = make_repo(tmp_path / "repo", FILES | {"settings.txt": "right\n"})
    case = with_experiments(root, "python app.py", [mode("good")])
    found = case.finish()
    assert (case.code, outcome(found)) == (5, "not_reproduced")
    assert "not reproduced" in found.experiments_note
    assert found.experiments == ()


def test_a_command_that_always_changes_its_tests_can_not_be_checked(tmp_path: Path) -> None:
    app = APP.replace('get("MODE", "")', 'get("MODE", "restore")')
    root = make_repo(tmp_path / "repo", FILES | {"app.py": app})
    found = with_experiments(root, "python app.py", [mode("good")]).finish()
    assert outcome(found) == "reproduced"
    assert "itself changes protected files" in found.experiments_note
