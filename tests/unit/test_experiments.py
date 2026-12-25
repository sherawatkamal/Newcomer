"""Proposals, budgets and scheduling. What happens in a container is in tests/docker."""

import asyncio
import json
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, cast

import pytest
from pydantic import ValidationError

from newcomer.errors import UserError
from newcomer.investigate.command import _read
from newcomer.investigate.commands import Recorder
from newcomer.investigate.experiments import (
    Baseline,
    Laboratory,
    NotAppliedError,
    ProposalError,
    _Attempt,
    duplicate_key,
    make_edit,
)
from newcomer.investigate.fingerprint import fingerprint
from newcomer.investigate.policy import Policy
from newcomer.investigate.schemas import (
    Edit,
    Environment,
    Execution,
    ExperimentBudget,
    ExperimentPlan,
    ExperimentResult,
    Hypothesis,
    Proposal,
    ReproductionSpec,
)
from newcomer.investigate.store import EventStore, read_investigation
from newcomer.sandbox.container import DockerSandbox
from newcomer.sandbox.prepared import PreparedImage
from newcomer.sandbox.slots import SandboxSlots, SlotPlan
from newcomer.sandbox.types import ExecResult, SandboxLimits

CONTRACT = ReproductionSpec(setup=(), command="python app.py", timeout_seconds=9)


def variable(value: str, expected: str = "passes", hypothesis: str = "H1") -> Proposal:
    return Proposal.model_validate(
        {
            "hypothesis_id": hypothesis,
            "action": {
                "kind": "intervene",
                "changes": [{"kind": "variable", "name": "MODE", "value": value}],
            },
            "expectation": {"kind": "target", "result": expected},
        }
    )


def package(name: str, version: str = "1.0", *more: dict[str, str]) -> Proposal:
    change = {"kind": "package", "language": "python", "name": name, "version": version}
    data = variable("x").model_dump(mode="json")
    data["action"]["changes"] = [change, *more]
    return Proposal.model_validate(data)


# --- What can be proposed ---


@pytest.mark.parametrize(
    "extra", [{"status": "refuted"}, {"outcome": "target_passes"}, {"command": "true"}, {"budget": 1}]
)
def test_a_proposal_has_no_place_for_what_is_ours(extra: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        Proposal.model_validate(variable("x").model_dump() | extra)
    with pytest.raises(ValidationError):
        Hypothesis.model_validate({"id": "H", "statement": "s", "category": "other", **extra})


@pytest.mark.parametrize(
    "change",
    [
        *({"kind": "edit", "path": path, "old": "a", "new": "b"}
          for path in ("/etc/passwd", "../x", "a/../../x", "a//b", "./a", ".git/config", "a\nb", "")),
        {"kind": "edit", "path": "a", "old": "", "new": "b"},
        {"kind": "edit", "path": "a", "old": "b", "new": "b"},
        {"kind": "package", "language": "python", "name": "a; rm -rf /", "version": "1"},
        {"kind": "package", "language": "python", "name": "--index-url", "version": "1"},
        {"kind": "package", "language": "node", "name": "a", "version": "latest"},
        {"kind": "package", "language": "node", "name": "a", "version": "1 --force"},
        {"kind": "runtime", "language": "python", "version": "3.12\n"},
        {"kind": "runtime", "language": "ruby", "version": "3"},
        {"kind": "variable", "name": "A=1", "value": "x"},
        {"kind": "variable", "name": "A", "value": "x\ny"},
        {"kind": "command", "command": "sed -i s/a/b/ app.py"},
    ],
)  # fmt: skip
def test_unsafe_or_vague_changes_are_refused(change: dict[str, str]) -> None:
    data = variable("x").model_dump(mode="json")
    data["action"]["changes"] = [change]
    with pytest.raises(ValidationError):
        Proposal.model_validate(data)


def test_a_prediction_must_fit_the_action() -> None:
    data = variable("x").model_dump(mode="json")
    for expectation in (
        {"kind": "output", "contains": "x"},
        {"kind": "target", "result": "passes", "error": "x"},
    ):
        with pytest.raises(ValidationError):
            Proposal.model_validate({**data, "expectation": expectation})


def test_a_plan_from_a_file(tmp_path: Path) -> None:
    file = tmp_path / "plan.json"
    plan = {
        "hypotheses": [{"id": "H1", "statement": "s", "category": "other"}],
        "experiments": [variable("x").model_dump(mode="json")],
    }
    file.write_text(json.dumps(plan))
    assert _read(file, ExperimentPlan, "list of experiments") == ExperimentPlan.model_validate(plan)
    plan["experiments"] = [variable("x", hypothesis="H2").model_dump(mode="json")]
    for content, problem in (
        (json.dumps(plan), "no hypothesis H2"),
        ("{", "Expecting"),
        ("[]", "valid dict"),
    ):
        file.write_text(content)
        with pytest.raises(UserError, match=problem):
            _read(file, ExperimentPlan, "list of experiments")
    with pytest.raises(UserError, match="Can't read"):
        _read(tmp_path / "none", ExperimentPlan, "list of experiments")


def test_which_experiments_are_the_same() -> None:
    same = [
        (package("Flask_Login"), package("flask-login")),
        (variable("x", hypothesis="H1"), variable("x", hypothesis="H2")),
        (variable("x", "passes"), variable("x", "original_failure")),
        (
            package("a", "1", {"kind": "variable", "name": "B", "value": "1"}),
            Proposal.model_validate(
                {
                    **variable("x").model_dump(mode="json"),
                    "action": {
                        "kind": "intervene",
                        "changes": [
                            {"kind": "variable", "name": "B", "value": "1"},
                            {"kind": "package", "language": "python", "name": "a", "version": "1"},
                        ],
                    },
                }
            ),
        ),
    ]
    for one, two in same:
        assert duplicate_key(one) == duplicate_key(two)
    different = [
        variable("x"),
        variable("y"),
        package("a"),
        package("a", "2"),
    ]
    assert len({duplicate_key(proposal) for proposal in different}) == len(different)


# --- Scheduling, without containers ---

Work = Callable[[str], Any]


class FakeLaboratory(Laboratory):
    """Only what happens inside a container is replaced."""

    work: Work

    async def _perform(self, attempt: _Attempt) -> ExperimentResult:
        name = attempt.experiment.id
        await self.work(name)
        output = self.recorder.store.save_output(self.recorder.id, f"{name}-target", "boom\n")
        attempt.execution = Execution(
            id=f"{name}-target", role="target", command="python app.py", exit_code=1, timed_out=False,
            truncated=False, lines=1, seconds=0,
        )  # fmt: skip
        attempt.fingerprint = fingerprint(f"{name}-target", output, 1, truncated=False)
        return attempt.result("original_failure", "still there", "contradicted")


@pytest.fixture
def store(tmp_path: Path) -> Iterator[EventStore]:
    with EventStore(tmp_path / "db") as opened:
        opened.append("inv", "investigation_started", {"repo": "r", "snapshot_sha256": "s", "notes": []})
        yield opened


async def laboratory(store: EventStore, work: Work, seconds: float = 60, most: int = 12) -> FakeLaboratory:
    baseline = Baseline(
        cast(Any, None), cast(Any, None), CONTRACT, "base", fingerprint("x", "boom\n", 1, truncated=False)
    )
    made = FakeLaboratory(
        baseline,
        Recorder(store, "inv"),
        ExperimentBudget(max_experiments=most, total_seconds=seconds),
        SandboxSlots(SlotPlan(2, 1024), SandboxLimits()),
        asyncio.get_running_loop().time() + seconds,
        PreparedImage("name", "sha256:image", "inv", "snapshot"),
        Policy(CONTRACT, {"app.py", "tests/a.py"}, lambda path: b"x"),
        baseline.original,
        frozenset(),
        Environment(base_image_id="base"),
        lambda line: None,
    )
    made.work = work
    for name in ("H1", "H2"):
        made.add_hypothesis(Hypothesis(id=name, statement="s", category="other"))
    return made


async def nothing(name: str) -> None:
    pass


def test_everything_is_recorded_before_an_experiment_runs(store: EventStore) -> None:
    async def main() -> None:
        seen = []

        async def work(name: str) -> None:
            seen.append([event for event in store.events("inv") if event.type == "experiment_scheduled"])

        await (await laboratory(store, work)).run_round([variable("a"), variable("b", hypothesis="H2")])
        assert [len(events) for events in seen] == [2, 2]
        saved = seen[0][0].data["experiment"]
        assert isinstance(saved, dict)
        assert saved["proposal"] == variable("a").model_dump(mode="json")
        assert (saved["snapshot_sha256"], saved["prepared_image_id"]) == ("snapshot", "sha256:image")
        assert saved["contract_sha256"] == CONTRACT.sha256
        assert saved["budget"] == {
            "max_experiments": 12,
            "max_observations": 8,
            "command_seconds": 300,
            "total_seconds": 60,
        }

    asyncio.run(main())


def test_the_same_change_runs_once_and_each_hypothesis_is_judged_by_its_own_prediction(
    store: EventStore,
) -> None:
    ran = []

    async def work(name: str) -> None:
        ran.append(name)

    async def main() -> list[ExperimentResult]:
        lab = await laboratory(store, work, most=1)
        first = await lab.run_round([variable("a"), variable("a", "original_failure", "H2")])
        return [*first, *await lab.run_round([variable("a", "original_failure")])]

    one, other, later = asyncio.run(main())
    assert ran == ["exp1"], "sharing costs nothing from the budget either"
    assert (one.prediction, other.prediction) == ("contradicted", "met")
    assert (other.duplicate_of, other.outcome) == ("exp1", "original_failure")
    assert other.fingerprint == one.fingerprint
    # A prediction made after the result is known proves nothing.
    assert (later.duplicate_of, later.prediction) == ("exp1", "undecided")
    assert "was known before" in later.reason


def test_duplicates_and_refused_experiments_never_run(store: EventStore) -> None:
    ran = []

    async def work(name: str) -> None:
        ran.append(name)

    async def main() -> list[ExperimentResult]:
        lab = await laboratory(store, work, most=3)
        edit = package("a").model_dump(mode="json")
        edit["action"]["changes"] = [{"kind": "edit", "path": "tests/a.py", "old": "x", "new": "y"}]
        first = await lab.run_round([variable("a"), variable("a"), Proposal.model_validate(edit)])
        return [*first, *await lab.run_round([variable("a"), variable("b"), variable("c")])]

    results = asyncio.run(main())
    assert ran == ["exp1", "exp5"]
    assert [result.outcome for result in results] == [
        "original_failure", "duplicate", "invalid", "duplicate", "original_failure", "budget_exhausted",
    ]  # fmt: skip
    assert results[1].duplicate_of == "exp1"
    found = read_investigation(store, "inv")
    assert [state.result for state in found.experiments] == results
    assert [state.status for state in found.hypotheses] == ["weakened", "proposed"]
    assert "policy_violation" in [event.type for event in store.events("inv")]


def test_one_that_breaks_does_not_stop_the_other_and_may_be_repeated(store: EventStore) -> None:
    async def work(name: str) -> None:
        if name == "exp1":
            raise RuntimeError("docker is gone")
        await asyncio.sleep(0.05)

    async def main() -> list[str]:
        lab = await laboratory(store, work)
        results = await lab.run_round([variable("a"), variable("b")])
        return [result.outcome for result in (*results, *await lab.run_round([variable("a")]))]

    assert asyncio.run(main()) == ["infrastructure_error", "original_failure", "original_failure"]


def test_time_that_runs_out_is_an_outcome_of_its_own(store: EventStore) -> None:
    async def work(name: str) -> None:
        await asyncio.sleep(0 if name == "exp1" else 60)

    async def main() -> list[ExperimentResult]:
        lab = await laboratory(store, work, seconds=0.2)
        first = await lab.run_round([variable("a"), variable("b")])
        return [*first, *await lab.run_round([variable("c")])]

    results = asyncio.run(main())
    assert [r.outcome for r in results] == ["original_failure", "budget_exhausted", "budget_exhausted"]
    assert "0.2 s" in results[1].reason


def test_a_timeout_that_is_not_ours_is_not_the_budget(store: EventStore) -> None:
    async def work(name: str) -> None:
        raise TimeoutError

    async def main() -> str:
        return (await (await laboratory(store, work)).run_round([variable("a")]))[0].outcome

    assert asyncio.run(main()) == "infrastructure_error"


def test_a_cancel_stops_all_and_is_recorded(store: EventStore) -> None:
    async def main() -> None:
        started = asyncio.Barrier(3)

        async def work(name: str) -> None:
            await started.wait()
            await asyncio.sleep(60)

        lab = await laboratory(store, work)
        round_ = asyncio.create_task(lab.run_round([variable("a"), variable("b")]))
        await started.wait()
        round_.cancel()
        with pytest.raises(asyncio.CancelledError):
            await round_

    asyncio.run(main())
    found = read_investigation(store, "inv")
    assert [state.result and state.result.outcome for state in found.experiments] == ["cancelled"] * 2
    assert [state.status for state in found.hypotheses] == ["proposed", "proposed"]


def test_hypotheses_must_refer_to_what_exists(store: EventStore) -> None:
    async def main() -> None:
        lab = await laboratory(store, nothing)
        with pytest.raises(ProposalError, match="already"):
            lab.add_hypothesis(Hypothesis(id="H1", statement="s", category="other"))
        with pytest.raises(ProposalError, match="no such output"):
            lab.add_hypothesis(
                Hypothesis(id="H3", statement="s", category="other", based_on=("run9-target",))
            )
        with pytest.raises(ProposalError, match="no hypothesis H9"):
            await lab.run_round([variable("a", hypothesis="H9")])

    asyncio.run(main())


@pytest.mark.parametrize(
    ("exit_code", "error"),
    [(64, NotAppliedError), (1, RuntimeError), (137, RuntimeError), (None, RuntimeError)],
)
def test_a_broken_container_is_not_blamed_on_the_edit(exit_code: int | None, error: type[Exception]) -> None:
    class Container:
        async def write_file(self, path: str, content: str) -> None: ...

        async def exec(self, command: str, *, timeout_seconds: float) -> ExecResult:
            return ExecResult(exit_code, None, "the text occurs 0 times", "No such container", False, 0.1)

    edit = Edit(path="app.py", old="a", new="b")
    with pytest.raises(error):
        asyncio.run(make_edit(cast(DockerSandbox, Container()), edit))
