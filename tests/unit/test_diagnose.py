"""The Diagnostic Agent's loop, with a fake model and without containers.

What the failing command does after a change comes from a small table. Everything else is real:
the policy, the budgets, the judging and the event store.
"""

import asyncio
import itertools
import json
from collections.abc import AsyncIterator, Callable, Iterator, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Literal

import httpx2
import pytest

from newcomer.investigate import agent as agent_module
from newcomer.investigate.agent import MAX_REJECTED_CLAIMS, diagnose
from newcomer.investigate.agent_prompts import DIAGNOSTIC_AGENT, TOOLS
from newcomer.investigate.commands import Recorder
from newcomer.investigate.evaluate import check_prediction, judge_output, judge_target
from newcomer.investigate.experiments import Baseline, Laboratory, _Attempt
from newcomer.investigate.fingerprint import fingerprint
from newcomer.investigate.policy import Policy
from newcomer.investigate.profile import profile_repo
from newcomer.investigate.report import exit_code, render_terminal, render_trace
from newcomer.investigate.schemas import (
    AgentBudget,
    Conclusion,
    Diagnosis,
    Edit,
    Environment,
    Execution,
    ExperimentBudget,
    ExperimentResult,
    Intervene,
    Investigation,
    Observe,
    OutputExpectation,
    ReproductionSpec,
    Run,
    TargetExpectation,
)
from newcomer.investigate.store import EventStore, read_investigation
from newcomer.investigate.tool_loop import MAX_BAD_TURNS, essential, list_files
from newcomer.models import openai_compatible
from newcomer.models.openai_compatible import OpenAICompatibleProvider
from newcomer.models.types import ModelError, ToolCall, Turn
from newcomer.repo.frozen import freeze_repo
from newcomer.sandbox.prepared import PreparedImage
from newcomer.sandbox.slots import SandboxSlots, SlotPlan
from newcomer.sandbox.types import SandboxLimits
from tests.fakes import FakeProvider, Reply, call
from tests.helpers import make_repo

FILES = {
    "app.py": "import settings\n\nif settings.SIZE < 1:\n    raise ValueError('size is too small')\n",
    "settings.py": "SIZE = 0\nNAME = 'x'\n",
    "tests/test_app.py": "def test_app():\n    assert True\n",
    "requirements.txt": "rich==14.0.0\n",
    "long.txt": "".join(f"line {n};\n" for n in range(1, 101)),
    "shop.py": "".join(
        f"class Shelf{n}:\n    def total_{n}(self):\n"
        + "".join(f"        step_{n}_{k} = {k}\n" for k in range(30))
        + f"        return step_{n}_0\n\n\n"
        for n in range(12)
    ),
    "uv.lock": "version = 1\n\n"
    + "".join(
        f'[[package]]\nname = "pack{n}"\nversion = "{n}.0"\n'
        f'dependencies = [\n    {{ name = "pack{n + 1}" }},\n]\n\n'
        for n in range(60)
    ),
}
FAILURE = (
    "Traceback (most recent call last):\n"
    '  File "/home/newcomer/repo/app.py", line 4, in <module>\n'
    "    raise ValueError('size is too small')\n"
    "ValueError: size is too small\n"
)
CONTRACT = ReproductionSpec(setup=(), command="python app.py", timeout_seconds=9)
Outcomes = Mapping[str, tuple[int, str]]
"""By the new text of an edit, or the command of an observation."""


class TableLaboratory(Laboratory):
    table: Outcomes
    ran: list[str]
    wait: float = 0
    last_edit: Outcomes = {}  # noqa: RUF012
    """The same, by the last of several edits."""

    async def _perform(self, attempt: _Attempt) -> ExperimentResult:
        name, proposal = attempt.experiment.id, attempt.experiment.proposal
        self.ran.append(name)
        await asyncio.sleep(self.wait)
        role: Literal["observation", "target"]
        action, expectation = proposal.action, proposal.expectation
        if isinstance(action, Observe):
            key, role = action.command, "observation"
        else:
            key, role = next(c.new for c in action.changes if isinstance(c, Edit)), "target"
            last = [c.new for c in action.changes if isinstance(c, Edit)][-1]
            if last in self.last_edit:
                key = last
        code, output = {**self.table, **self.last_edit}.get(key, (1, FAILURE))
        self.recorder.store.save_output(self.recorder.id, f"{name}-{role}", output)
        execution = Execution(
            id=f"{name}-{role}", role=role, command=key, exit_code=code, timed_out=False,
            truncated=False, lines=1, seconds=1,
        )  # fmt: skip
        self.recorder.record("command_finished", experiment=name, execution=execution)
        attempt.execution = execution
        if isinstance(expectation, OutputExpectation):
            outcome, prediction, reason = judge_output(expectation, execution, output)
            return attempt.result(outcome, reason, prediction)
        assert isinstance(expectation, TargetExpectation)
        found = fingerprint(execution.id, output, code, truncated=False) if code else None
        attempt.fingerprint = found
        outcome, reason, attempt.comparison = judge_target(execution, found, None, self.control)
        prediction, why = check_prediction(expectation, outcome, False)
        return attempt.result(outcome, f"{reason} {why}", prediction)


@dataclass
class Investigated:
    diagnosis: Diagnosis | None
    found: Investigation
    model: FakeProvider
    ran: list[str]
    events: list[str]
    trace: str
    screen: str
    log: list[str] = field(default_factory=list)

    def refusals(self) -> list[str]:
        return [line for line in self.log if " refused. " in line]


Investigate = Callable[..., Investigated]


@pytest.fixture
def investigate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Investigate]:
    root = make_repo(tmp_path / "repo", FILES)
    log: list[str] = []
    ran: list[str] = []

    def run(
        *replies: Reply,
        table: Outcomes | None = None,
        last_edit: Outcomes | None = None,
        rounds: int = 6,
        turns: int = 30,
        tokens: int = 250_000,
        calls: int = 60,
        observations: int = 8,
        failure: str = FAILURE,
        experiments: int = 12,
        seconds: float = 60,
        wait: float = 0,
        cancel_after: float | None = None,
        broken: Exception | None = None,
        provider: Any = None,
    ) -> Investigated:
        model = provider or FakeProvider(*replies)

        @asynccontextmanager
        async def open_laboratory(
            baseline: Baseline, recorder: Recorder, *, budget: Any, slots: Any, deadline: float, log: Any
        ) -> AsyncIterator[Laboratory]:
            if broken:
                raise broken
            repo = baseline.repo
            made = TableLaboratory(
                baseline, recorder, budget, slots, deadline,
                PreparedImage("name", "sha256:image", recorder.id, repo.sha256),
                Policy(CONTRACT, [file.path for file in repo.files], repo.read),
                baseline.original, frozenset(), Environment(base_image_id="base"), log,
            )  # fmt: skip
            made.table, made.ran, made.wait, made.last_edit = table or {}, ran, wait, last_edit or {}
            yield made

        async def open_slots(limits: SandboxLimits, wanted: int) -> SandboxSlots:
            return SandboxSlots(SlotPlan(2, 1024), limits)

        monkeypatch.setattr(agent_module, "open_laboratory", open_laboratory)
        monkeypatch.setattr(agent_module, "open_slots", open_slots)

        async def main(store: EventStore) -> Diagnosis | None:
            with freeze_repo(root) as repo:
                recorder = Recorder(store, "inv")
                recorder.record("investigation_started", repo="repo", snapshot_sha256=repo.sha256, notes=[])
                recorder.record("contract_frozen", contract=CONTRACT, sha256=CONTRACT.sha256, given=[])
                output = store.save_output("inv", "run1-target", failure)
                original = fingerprint("run1-target", output, 1, truncated=False)
                task = asyncio.ensure_future(
                    diagnose(
                        model,
                        Baseline(repo, profile_repo(repo), CONTRACT, "base", original),
                        Run(number=1, status="failed", fingerprint=original),
                        recorder,
                        budget=ExperimentBudget(
                            max_experiments=experiments, max_observations=observations, total_seconds=seconds
                        ),
                        agent_budget=AgentBudget(
                            max_rounds=rounds, max_turns=turns, max_tokens=tokens, max_tool_calls=calls
                        ),
                        limits=SandboxLimits(),
                        log=log.append,
                    )
                )
                diagnosis = None
                if cancel_after is None:
                    diagnosis = await task
                else:
                    await asyncio.sleep(cancel_after)
                    task.cancel()
                    with pytest.raises(asyncio.CancelledError):
                        await task
                recorder.record("finished", conclusion=Conclusion(outcome="reproduced", reason="Twice."))
                return diagnosis

        with EventStore(tmp_path / "db") as store:
            diagnosis = asyncio.run(main(store))
            found = read_investigation(store, "inv")
            events = [event.type for event in store.events("inv")]
            assert found.diagnosis, "however it ends, there must be a recorded diagnosis"
            assert events.count("diagnosis_recorded") == 1
            assert diagnosis in (None, found.diagnosis)
            return Investigated(
                diagnosis, found, model, ran, events, render_trace(store, found), render_terminal(found), log
            )

    yield run


def suspect(*names: str) -> Turn:
    return call(
        "propose_hypotheses",
        hypotheses=[
            {"id": name, "statement": f"{name} is wrong", "category": "configuration"} for name in names
        ],
    )


def edit(new: str, path: str = "settings.py", old: str = "SIZE = 0") -> dict[str, str]:
    return {"kind": "edit", "path": path, "old": old, "new": new}


def change(name: str, *changes: Mapping[str, str], expect: str = "passes") -> ToolCall:
    arguments = {"hypothesis_id": name, "changes": list(changes), "expect": expect}
    return ToolCall(f"{name}-{len(changes)}", "test_change", arguments)


def together(*calls: ToolCall) -> Turn:
    return Turn("", list(calls), input_tokens=100, output_tokens=10)


def claim(name: str | None, *evidence: str, conclusion: str = "diagnosis", unavailable: str = "") -> Turn:
    return call(
        "finish",
        conclusion=conclusion,
        hypothesis_id=name or "",
        explanation="Because.",
        evidence=list(evidence),
        unavailable=unavailable,
    )


FIXED = {"SIZE = 1": (0, "ok\n")}


# --- Investigations that end with an answer ---


def test_it_reads_suspects_tests_and_finishes(investigate: Investigate) -> None:
    done = investigate(
        call("read_file", path="settings.py"),
        suspect("H1", "H2"),
        together(change("H1", edit("SIZE = 1")), change("H2", edit("NAME = 'y'", old="NAME = 'x'"))),
        claim("H1", "exp1"),
        table=FIXED,
    )
    assert done.diagnosis and done.diagnosis.outcome == "intervention_validated"
    assert "not a verified repair" in done.diagnosis.reason
    assert [state.status for state in done.found.hypotheses] == ["intervention_validated", "weakened"]
    usage = done.found.agent
    assert usage and (usage.turns, usage.rounds, usage.files_read, usage.refused_calls) == (4, 1, 1, 0)
    assert (usage.input_tokens, usage.output_tokens) == (400, 40)
    assert "SIZE = 0" in done.model.received[1]
    assert "H1 is now intervention_validated" in done.model.received[3]
    for kind in ("model_requested", "model_replied", "file_inspected", "diagnosis_claimed"):
        assert kind in done.events
    assert exit_code(done.found) == 1, "the failure is still there"
    screen = " ".join(done.screen.split())
    assert "Cause found, and a change confirms it" in screen
    assert "Because. Written by the model. Based on: exp1" in screen
    assert "settings.py, lines 1 to 2" in done.trace


def test_a_failed_experiment_leads_to_another_hypothesis(investigate: Investigate) -> None:
    done = investigate(
        suspect("H1", "H2"),
        together(change("H1", edit("SIZE = -1"))),
        together(
            ToolCall("a", "abandon_hypothesis", {"hypothesis_id": "H1", "reason": "it still fails"}),
            *suspect("H3").tool_calls,
        ),
        together(change("H1", edit("SIZE = 7"))),
        together(change("H3", edit("SIZE = 1"))),
        claim("H3", "exp2"),
        table=FIXED,
    )
    assert done.diagnosis and done.diagnosis.outcome == "intervention_validated"
    states = {state.hypothesis.id: state for state in done.found.hypotheses}
    assert (states["H1"].status, states["H1"].abandoned) == ("weakened", "it still fails")
    assert "still fails" in done.screen
    assert "You abandoned H1" in done.refusals()[0]
    assert "round 2, after exp1: original_failure, prediction contradicted. Then" in done.trace
    assert "abandoned H1, proposed H3" in done.trace


def test_the_same_experiment_for_two_hypotheses_runs_once(investigate: Investigate) -> None:
    done = investigate(
        suspect("H1", "H2"),
        together(change("H1", edit("SIZE = 1")), change("H2", edit("SIZE = 1"), expect="original_failure")),
        claim("H1", "exp1"),
        table=FIXED,
    )
    assert done.ran == ["exp1"]
    assert [state.status for state in done.found.hypotheses] == ["intervention_validated", "weakened"]
    second = done.found.experiments[1].result
    assert second and (second.duplicate_of, second.prediction) == ("exp1", "contradicted")


def test_honest_ends_without_a_cause(investigate: Investigate) -> None:
    done = investigate(
        suspect("H1", "H2"),
        together(change("H1", edit("SIZE = -1"))),
        claim(None, "exp1", conclusion="no_diagnosis"),
    )
    assert done.diagnosis and done.diagnosis.outcome == "inconclusive"
    assert exit_code(done.found) == 5


def test_an_observation_alone_is_not_a_validation(investigate: Investigate) -> None:
    look = call("observe", hypothesis_id="H1", command="cat settings.py", expect_contains="SIZE = 0")
    done = investigate(
        suspect("H1", "H2"),
        look,
        claim("H1", "exp1"),
        together(change("H1", edit("SIZE = -1"), expect="different_failure")),
        claim("H1", "exp1"),
        claim(None, "exp1", conclusion="no_diagnosis"),
        table={"cat settings.py": (0, "SIZE = 0\n")},
    )
    assert "Test a cause with test_change first" in done.refusals()[0]
    assert done.diagnosis and done.diagnosis.outcome == "inconclusive"
    assert "intervention_validated" not in [state.status for state in done.found.hypotheses]


# --- Corrections after the first evaluation ---


def test_a_change_can_build_on_an_earlier_one(investigate: Investigate) -> None:
    further = ToolCall("b", "test_change", {
        "hypothesis_id": "H1", "builds_on": "exp1", "expect": "passes",
        "changes": [edit("SIZE = 1", old="SIZE = None")],
    })  # fmt: skip
    done = investigate(
        suspect("H1", "H2"),
        together(change("H1", edit("SIZE = None"))),
        together(change("H1", edit("SIZE = 1", old="SIZE = None"))),
        together(further),
        claim("H1", "exp2"),
        table={"SIZE = None": (1, FAILURE.replace("ValueError: size is too small", "TypeError: no size"))},
        last_edit={"SIZE = 1": (0, "ok\n")},
    )
    first, second = (state for state in done.found.experiments)
    assert first.result and (first.result.outcome, first.result.prediction) == (
        "different_failure",
        "undecided",
    )
    told = done.model.received[2]
    assert "TypeError: no size" in told and "builds_on exp1" in told
    assert "use builds_on" in done.refusals()[0], "nothing carries over by itself"
    assert isinstance(second.experiment.proposal.action, Intervene)
    news = [c.new for c in second.experiment.proposal.action.changes if isinstance(c, Edit)]
    assert news == ["SIZE = None", "SIZE = 1"], "the record holds every change"
    assert second.experiment.proposal.builds_on == "exp1"
    assert done.diagnosis and done.diagnosis.outcome == "intervention_validated"


def test_builds_on_must_name_a_change(investigate: Investigate) -> None:
    look = ToolCall("o", "observe", {"hypothesis_id": "H1", "command": "ls", "expect_exit_code": 1})
    wrong = [
        ToolCall("b", "test_change", {
            "hypothesis_id": "H1", "builds_on": name, "changes": [edit("SIZE = 1")], "expect": "passes",
        }) for name in ("exp1", "exp7")
    ]  # fmt: skip
    done = investigate(suspect("H1", "H2"), together(look), together(*wrong), turns=3)
    assert ["must name an earlier experiment" in text for text in done.refusals()] == [True, True]


def test_what_ran_before_costs_no_round(investigate: Investigate) -> None:
    wrong = change("H1", edit("SIZE = -1"))
    done = investigate(
        suspect("H1", "H2"),
        together(wrong),
        together(wrong),
        together(change("H2", edit("SIZE = -1"))),
        together(change("H2", edit("SIZE = 1"))),
        together(change("H1", edit("SIZE = 1"))),
        claim("H2", "exp4"),
        table=FIXED,
        rounds=2,
    )
    assert done.ran == ["exp1", "exp4"]
    assert done.found.agent and done.found.agent.rounds == 2
    results = [state.result for state in done.found.experiments if state.result]
    assert [result.outcome for result in results][1:3] == ["duplicate", "original_failure"]
    assert results[2].prediction == results[4].prediction == "undecided", "written when it was known"
    assert done.diagnosis and done.diagnosis.outcome == "intervention_validated"


def _lost(message: object) -> Turn:
    raise ModelError("the server is gone")


@pytest.mark.parametrize(
    "ending",
    [
        [Turn("Hm.")] * MAX_BAD_TURNS,
        [claim("H1", "exp1")] * 2 + [claim("H2", "exp1")],
        [_lost],
        [claim(None, conclusion="no_diagnosis")],
    ],
)
def test_after_the_last_round_it_was_the_budget(investigate: Investigate, ending: list[Reply]) -> None:
    done = investigate(suspect("H1", "H2"), together(change("H1", edit("SIZE = -1"))), *ending, rounds=1)
    assert done.diagnosis and done.diagnosis.outcome == "budget_exhausted"
    assert "All 1 rounds" in done.diagnosis.reason
    assert exit_code(done.found) == 5


def test_a_missing_hypothesis_is_taken_only_from_what_the_call_says(investigate: Investigate) -> None:
    def without(description: str, new: str) -> ToolCall:
        named = {"kind": "edit", "name": "settings.py", "old": "SIZE = 0", "new": new}
        arguments = {"changes": [named], "expect": "passes", "description": description}
        return ToolCall("w", "test_change", arguments)

    done = investigate(
        suspect("H1", "H2"),
        together(without("Try it", "SIZE = 1"), without("H1, or maybe H2", "SIZE = 1")),
        together(without("Test H2: another size", "SIZE = 1")),
        call("finish", conclusion="diagnosis", explanation="Because.", evidence=["exp1"]),
        table=FIXED,
    )
    assert ["needs hypothesis_id. Your hypotheses: H1, H2" in text for text in done.refusals()] == [True] * 2
    assert "refers only to H2" in done.model.received[3]
    assert [state.status for state in done.found.hypotheses] == ["proposed", "intervention_validated"]
    assert done.diagnosis and done.diagnosis.claim and done.diagnosis.claim.hypothesis_id == "H2"


REFUSED_LOGIN = FAILURE.replace("ValueError: size is too small", "KeyError: 'HARBOR_API_KEY'")


def test_blocked_needs_the_failing_command_to_say_so(investigate: Investigate) -> None:
    done = investigate(
        claim(None, "run1-target", conclusion="blocked"),
        claim(None, "run1-target", conclusion="blocked", unavailable="HARBOR_API_KEY"),
        failure=REFUSED_LOGIN,
    )
    assert "Name what is not available" in done.refusals()[0]
    assert done.diagnosis and done.diagnosis.outcome == "blocked"
    assert "HARBOR_API_KEY" in done.diagnosis.reason
    assert exit_code(done.found) == 4


def test_blocked_without_proof_is_uncertain(investigate: Investigate) -> None:
    look = call("observe", hypothesis_id="H1", command="echo no API_KEY", expect_contains="API_KEY")
    done = investigate(
        suspect("H1", "H2"),
        look,
        claim(None, "exp1", conclusion="blocked", unavailable="API_KEY"),
        claim(None, "run1-target", conclusion="blocked", unavailable="size is"),
        claim(None, "run1-target", conclusion="blocked", unavailable="a database"),
        table={"echo no API_KEY": (0, "no API_KEY\n")},
    )
    assert len(done.refusals()) == 2
    assert done.diagnosis and done.diagnosis.outcome == "inconclusive"


# --- Claims, invalid calls and what isn't allowed ---


def test_claims_without_evidence_are_not_accepted(investigate: Investigate) -> None:
    done = investigate(
        suspect("H1", "H2"),
        together(change("H1", edit("SIZE = -1")), change("H2", edit("SIZE = 1"))),
        claim("H1", "exp1"),
        claim("H2", "exp9"),
        claim("H2", "exp1"),
        table=FIXED,
    )
    unproven, unknown = done.refusals()
    assert done.diagnosis
    unrelated = done.diagnosis.reason  # the third ends it
    assert "H1 is only weakened" in unproven
    assert "no experiment or output called exp9" in unknown
    assert "must include one of these experiments: exp2" in unrelated
    assert MAX_REJECTED_CLAIMS == 3
    assert (done.diagnosis.outcome, done.diagnosis.claim) == ("inconclusive", None)
    assert "experiments had validated H2" in unrelated


def test_invalid_calls_get_a_useful_answer(investigate: Investigate) -> None:
    bad: Sequence[tuple[Turn, str]] = [
        (call("run_command", command="ls"), "There is no tool 'run_command'"),
        (Turn("", [ToolCall("a", "read_file", None)]), "not valid JSON"),
        (call("read_file"), "also needs: path"),
        (call("search_files", text="SIZE"), ""),
        (call("read_file", path="../../etc/passwd"), "There is no file"),
        (together(change("H9", edit("SIZE = 1"))), "Call propose_hypotheses first"),
        (suspect("H1"), ""),
        (together(change("H1", edit("SIZE = 1"))), "alternative explanation"),
        (suspect("H2"), ""),
        (together(change("H1", {"kind": "edit", "path": "settings.py"})), "edit also needs: old, new"),
        (together(change("H1")), "changes is empty"),
        (call("read_file", path="app.py", why="to look"), ""),
        (suspect("H2"), "H2"),
        (together(change("H1", edit("SIZE = 1", old="SIZE = 5"))), "occurs 0 times"),
        (together(change("H1", edit("SIZE = 1", path="none.py"))), "none.py"),
        (call("search_files", text="NAME"), ""),
        (claim(None, "exp1"), "must name"),
        (claim(None, conclusion="no_diagnosis"), "No experiment has changed anything yet"),
        (together(change("H1", edit("SIZE = 1"))), ""),
        (claim("H1", "exp1"), ""),
    ]  # fmt: skip
    done = investigate(*[turn for turn, _ in bad], table=FIXED)
    wanted = [text for _, text in bad if text]
    assert len(done.refusals()) == len(wanted)
    for text, refusal in zip(wanted, done.refusals(), strict=True):
        assert text in refusal
    assert any(
        "Ignored: why. read_file only has: path, first_line, last_line." in text
        for text in done.model.received
    )
    assert done.diagnosis and done.diagnosis.outcome == "intervention_validated"
    assert done.found.agent and done.found.agent.refused_calls == len(wanted)
    assert done.events.count("tool_call_refused") == len(wanted)


@pytest.mark.parametrize(
    "forbidden",
    [
        edit("assert 1", path="tests/test_app.py", old="assert True"),
        {"kind": "variable", "name": "PYTEST_ADDOPTS", "value": "-k nothing"},
        edit("x", path="/etc/passwd"),
        edit("x", path=".git/config"),
        {"kind": "command", "command": "rm -rf ."},
    ],
)
def test_forbidden_changes_never_reach_a_container(
    investigate: Investigate, forbidden: dict[str, str]
) -> None:
    done = investigate(
        suspect("H1", "H2"),
        together(change("H1", forbidden)),
        call("test_change", hypothesis_id="H1", changes=[edit("SIZE = 1")], expect="passes", command="true"),
        claim("H1", "exp1"),
        table=FIXED,
    )
    assert len(done.refusals()) == 1
    assert done.ran == ["exp1"]
    assert "Ignored: command" in done.model.received[3], "the failing command is not the model's to choose"


def test_calls_that_go_in_circles_end_the_investigation(investigate: Investigate) -> None:
    same = [call("search_files", text="SIZE") for _ in range(2 + MAX_BAD_TURNS)]
    done = investigate(*same)
    assert done.diagnosis and done.diagnosis.outcome == "error"
    assert "no usable tool call" in done.diagnosis.reason
    assert "exactly this call before" in done.refusals()[0]
    assert exit_code(done.found) == 2


# --- Limits, stops and breakdowns ---


def test_budgets_end_it(investigate: Investigate) -> None:
    done = investigate(
        suspect("H1", "H2"),
        together(change("H1", edit("SIZE = -1"))),
        together(change("H1", edit("SIZE = -2"))),
        claim(None, "exp1", conclusion="no_diagnosis"),
        rounds=1,
    )
    assert "All 1 rounds of changes were used" in done.refusals()[0]
    assert done.ran == ["exp1"]


def test_the_number_of_experiments_counts_within_a_round(investigate: Investigate) -> None:
    done = investigate(
        suspect("H1", "H2"),
        together(change("H1", edit("SIZE = -1")), change("H2", edit("SIZE = -2"))),
        claim(None, "exp1", conclusion="no_diagnosis"),
        experiments=1,
    )
    assert "not that many changes left" in done.refusals()[0]
    assert done.ran == ["exp1"]


def test_running_out_of_replies_or_time_says_what_was_shown(investigate: Investigate) -> None:
    done = investigate(suspect("H1", "H2"), together(change("H1", edit("SIZE = 1"))), table=FIXED, turns=2)
    assert done.diagnosis and done.diagnosis.outcome == "budget_exhausted"
    assert "experiments had validated H1" in done.diagnosis.reason
    assert exit_code(done.found) == 5


def test_running_out_of_time(investigate: Investigate) -> None:
    done = investigate(suspect("H1", "H2"), together(change("H1", edit("SIZE = 1"))), seconds=0.3, wait=30)
    assert done.diagnosis and done.diagnosis.outcome in ("budget_exhausted", "inconclusive")
    assert done.found.experiments[0].result


def test_cancelling_records_what_was_going_on(investigate: Investigate) -> None:
    done = investigate(
        suspect("H1", "H2"), together(change("H1", edit("SIZE = 1"))), wait=30, cancel_after=0.5
    )
    assert done.found.diagnosis and done.found.diagnosis.outcome == "cancelled"
    result = done.found.experiments[0].result
    assert result and result.outcome == "cancelled"


def _fails(error: Exception) -> Reply:
    def reply(message: object) -> Turn:
        raise error

    return reply


def test_a_model_that_breaks_is_not_an_answer(investigate: Investigate) -> None:
    done = investigate(suspect("H1", "H2"), _fails(ModelError("the server is gone")))
    assert done.diagnosis and done.diagnosis.outcome == "error"
    assert "the server is gone" in done.diagnosis.reason


def _server(*answers: Turn | int, text: str = "no") -> tuple[OpenAICompatibleProvider, list[dict[str, Any]]]:
    """The real client. Its server answers with these, a number being the status of an error."""
    left, bodies = list(answers), list[dict[str, Any]]()

    def handle(request: httpx2.Request) -> httpx2.Response:
        bodies.append(json.loads(request.content))
        one = left.pop(0)
        if isinstance(one, int):
            return httpx2.Response(one, text=text)
        calls = [
            {"id": f"{len(bodies)}-{n}", "function": {"name": c.name, "arguments": json.dumps(c.arguments)}}
            for n, c in enumerate(one.tool_calls)
        ]
        reply = {"role": "assistant", "content": one.text, "tool_calls": calls}
        usage = {"prompt_tokens": len(json.dumps(bodies[-1])) // 4, "completion_tokens": 10}
        return httpx2.Response(200, json={"choices": [{"message": reply}], "usage": usage})

    transport = httpx2.MockTransport(handle)
    return OpenAICompatibleProvider(
        "http://localhost:1/v1", "m", context_tokens=32768, reply_timeout_seconds=5, transport=transport
    ), bodies


@pytest.fixture
def quick(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(openai_compatible, "RETRY_WAITS", (0.01, 0.01))


SOLVED = (
    suspect("H1", "H2"), 500, 503, together(change("H1", edit("SIZE = 1"))), 500, claim("H1", "exp1"),
)  # fmt: skip


@pytest.mark.usefixtures("quick")
def test_an_investigation_survives_a_server_that_trips(investigate: Investigate, tmp_path: Path) -> None:
    server, bodies = _server(*SOLVED, text="XML syntax error. token=ghp_" + "a1B2" * 9)
    done = investigate(provider=server, table=FIXED)
    assert done.diagnosis and done.diagnosis.outcome == "intervention_validated"
    assert done.found.agent and (done.found.agent.turns, done.found.agent.retries) == (3, 3)
    assert done.ran == ["exp1"] and len(bodies) == 6 and "model_failed" not in done.events
    with EventStore(tmp_path / "db") as store:
        retried = [event.data for event in store.events("inv") if event.type == "model_retried"]
    assert [(r["turn"], r["retry"], r["most"], r["status"]) for r in retried] == [
        (2, 1, 2, 500), (2, 2, 2, 503), (3, 1, 2, 500),
    ]  # fmt: skip
    assert "XML syntax error" in str(retried[0]["reason"]) and "ghp_a1B2" not in str(retried)
    assert "reply 2, retry 1 of 2: The model server answered 500" in done.trace
    assert "3 retries after server errors" in " ".join(done.screen.split())


@pytest.mark.usefixtures("quick")
@pytest.mark.parametrize(
    ("answers", "attempts", "transient"), [((500, 500, 500), 3, True), ((400,), 1, False)]
)
def test_a_server_that_stays_broken_ends_it_with_the_reason(
    investigate: Investigate, tmp_path: Path, answers: tuple[int, ...], attempts: int, transient: bool
) -> None:
    server, bodies = _server(*answers)
    done = investigate(provider=server)
    assert done.diagnosis and done.diagnosis.outcome == "error" and len(bodies) == attempts
    assert f"answered {answers[0]}" in done.diagnosis.reason
    with EventStore(tmp_path / "db") as store:
        (failed,) = [event.data for event in store.events("inv") if event.type == "model_failed"]
    assert (failed["attempts"], failed["transient"]) == (attempts, transient)


@pytest.mark.usefixtures("quick")
def test_retries_count_as_replies_in_the_budget(investigate: Investigate) -> None:
    server, bodies = _server(500, 500)
    done = investigate(provider=server, turns=2)
    assert done.diagnosis and done.diagnosis.outcome == "budget_exhausted" and len(bodies) == 2
    assert "All 2 replies of the model" in done.diagnosis.reason and "answered 500" in done.diagnosis.reason


def test_the_time_limit_also_ends_the_wait_before_a_retry(investigate: Investigate) -> None:
    server, bodies = _server(500)
    done = investigate(provider=server, seconds=0.5)
    assert done.diagnosis and done.diagnosis.outcome == "budget_exhausted" and len(bodies) == 1
    assert "for the investigation were over" in done.diagnosis.reason
    assert done.events.count("model_retried") == 1


def test_cancelling_while_it_waits_for_a_retry(investigate: Investigate) -> None:
    server, bodies = _server(500)
    done = investigate(provider=server, cancel_after=0.5)
    assert done.found.diagnosis and done.found.diagnosis.outcome == "cancelled" and len(bodies) == 1
    assert done.found.agent and done.found.agent.retries == 1


def test_a_broken_laboratory_is_not_an_answer(investigate: Investigate) -> None:
    done = investigate(broken=RuntimeError("docker is gone"))
    assert done.diagnosis and done.diagnosis.outcome == "error"
    assert "docker is gone" in done.diagnosis.reason


# --- What the model is told ---


def test_the_first_message_is_enough_to_begin_and_no_more(investigate: Investigate) -> None:
    done = investigate(call("search_files", text="NAME"), turns=1)
    first = done.model.received[0]
    for text in ("python app.py", "ValueError: size is too small", "rich==14.0.0", "settings.py", "6 rounds"):
        assert text in first
    assert "SIZE = 0" not in first, "files are read only when asked for"
    assert "raise ValueError" in first, "except the lines around the failure"


def test_the_prompt_is_the_same_for_every_project_and_names_no_sample() -> None:
    from tests.broken_answers import ANSWERS, REPAIRS

    told = (DIAGNOSTIC_AGENT + str(TOOLS)).lower()
    hints = [answer.folder for answer in ANSWERS]
    hints += ["werkzeug", "flask", "dateutil", "cgi", "cachesecond", "cacheminutes", "round", "csv", "esm"]
    hints += [new.strip().lower() for repair in REPAIRS.values() for _, _, new in repair]
    for hint in hints:
        assert hint not in told.replace("not a pattern", "")


def test_no_tool_lets_the_model_decide_a_result() -> None:
    fields = {name for tool in TOOLS for name in tool.parameters["properties"]}
    assert not fields & {"status", "outcome", "result", "prediction", "budget", "rounds", "setup", "timeout"}
    assert isinstance(Intervene.model_fields["kind"].default, str)


# --- Stage 5.1: separate budgets, readable duplicates, less context ---


def looking(command: str, name: str = "H1") -> ToolCall:
    return ToolCall(
        command, "observe", {"hypothesis_id": name, "command": command, "expect_contains": "SIZE"}
    )


def test_looking_uses_up_no_rounds_of_changes(investigate: Investigate) -> None:
    done = investigate(
        suspect("H1", "H2"),
        together(looking("cat a")),
        together(looking("cat b"), looking("cat c")),
        together(looking("cat d")),
        together(change("H1", edit("SIZE = 1"))),
        together(looking("cat d")),
        claim("H1", "exp4"),
        table=FIXED,
        rounds=1,
    )
    assert "You looked 3 times without testing a change" in done.refusals()[0]
    usage = done.found.agent
    assert usage and (usage.rounds, usage.interventions, usage.observations) == (1, 1, 3)
    assert done.diagnosis and done.diagnosis.outcome == "intervention_validated"
    assert "1 changes in 1 rounds, 3 observations" in " ".join(done.screen.split())


def test_observations_have_a_limit_of_their_own(investigate: Investigate) -> None:
    done = investigate(
        suspect("H1", "H2"),
        together(looking("cat a"), looking("cat b")),
        together(change("H1", edit("SIZE = 1"))),
        claim("H1", "exp2"),
        table=FIXED,
        observations=1,
    )
    assert "All 1 observations of the budget were used. You can still use test_change" in done.refusals()[0]
    assert done.ran == ["exp1", "exp2"]
    assert done.diagnosis and done.diagnosis.outcome == "intervention_validated"


def test_the_output_of_a_repeated_experiment_can_be_read(investigate: Investigate) -> None:
    wrong = change("H1", edit("SIZE = -1"))
    done = investigate(
        suspect("H1", "H2"),
        together(wrong),
        together(change("H2", edit("SIZE = -1"))),
        *[call("read_output", output_id=name) for name in ("exp2-target", "exp2", "exp1", "exp9")],
        claim(None, "exp1", conclusion="no_diagnosis"),
        table={"SIZE = -1": (1, FAILURE + "Tried minus one.\n")},
    )
    assert done.ran == ["exp1"]
    usage = done.found.agent
    assert usage and (usage.interventions, usage.repeated, usage.rounds) == (1, 1, 1)
    alias, short, own, unknown = done.model.received[4:8]
    for told in (alias, short, own):
        assert "Tried minus one." in told and "exp1-target, lines 1 to" in told
    assert "exp2-target is the output of exp1-target" in alias
    assert "The latest are: exp1-target" in unknown


def test_a_new_error_is_shown_with_the_changed_code(investigate: Investigate) -> None:
    broke = FAILURE.replace("/home/newcomer/repo/app.py", "/work/repo/settings.py").replace(
        "line 4", "line 1"
    )
    done = investigate(
        suspect("H1", "H2"),
        together(change("H1", edit("SIZE = None"))),
        claim(None, "exp1", conclusion="no_diagnosis"),
        table={"SIZE = None": (1, broke.replace("ValueError: size is too small", "AssertionError: 3 != 4"))},
    )
    told = json.loads(done.model.received[2])[0]
    assert "AssertionError: 3 != 4" in told
    assert "settings.py with your change, from line 1:\nSIZE = None\nNAME = 'x'" in told
    assert "its result is not the expected one" in told
    assert "without builds_on" in told and "use builds_on exp1" in told


@pytest.mark.parametrize(
    ("limit", "reason"),
    [
        ({"tokens": 200}, "All 200 tokens of the budget"),
        ({"calls": 2}, "All 2 tool calls"),
        ({"turns": 2}, "All 2 replies of the model"),
    ],
)
def test_each_exhausted_budget_is_named(investigate: Investigate, limit: dict[str, int], reason: str) -> None:
    done = investigate(
        call("search_files", text="SIZE"), call("search_files", text="NAME"), suspect("H1", "H2"), **limit
    )
    assert done.diagnosis and done.diagnosis.outcome == "budget_exhausted"
    assert reason in done.diagnosis.reason


_ids = itertools.count()


def reading(first: int | None = None, last: int | None = None, path: str = "long.txt") -> Turn:
    lines = {"first_line": first, "last_line": last}
    arguments = {"path": path, **{name: n for name, n in lines.items() if n}}
    return together(ToolCall(f"read-{next(_ids)}", "read_file", arguments))


def searching(text: str, **more: str) -> Turn:
    return together(ToolCall(f"search-{next(_ids)}", "search_files", {"text": text, **more}))


def test_the_same_lines_are_not_sent_twice(investigate: Investigate) -> None:
    done = investigate(
        reading(last=60), reading(), reading(5, 58), reading(50, 100), reading(10, 20), suspect("H1"), turns=6
    )
    first, again, inside, further, few = (json.loads(text)[0] for text in done.model.received[1:6])
    assert "line 60;" in first and "line 61;" not in first
    assert "Lines 1 to 60 of long.txt are shown above" in again and "first_line 61" in again
    assert "Lines 5 to 58 of long.txt are shown above" in inside
    assert "lines 61 to 100 of 100 (lines 50 to 60 are shown above)" in further
    assert "line 60;" not in further and "line 100;" in further
    assert "line 10;" in few and "line 21;" not in few, "a few lines cost less than asking again"


def test_a_short_part_becomes_the_whole_function(investigate: Investigate) -> None:
    done = investigate(reading(50, 55, "shop.py"), suspect("H1"), turns=2)
    shown = json.loads(done.model.received[1])[0]
    # Shelf1 with its method, and lines around it: a few lines alone rarely are enough.
    assert "class Shelf1:" in shown and "return step_1_0" in shown
    assert shown.count("\n") >= 60


def test_reading_a_file_bit_by_bit_is_stopped(investigate: Investigate) -> None:
    parts = [reading(n, n + 45, "shop.py") for n in range(1, 320, 46)]
    done = investigate(
        *parts, searching("def total_9"), reading(400, 405, "shop.py"), suspect("H1"), turns=10
    )
    answers = [json.loads(text)[0] for text in done.model.received[1:10]]
    assert "Where its functions and classes begin:" in answers[2] and "class Shelf11:" in answers[2]
    assert not any("Where its functions" in answer for n, answer in enumerate(answers) if n != 2)
    assert "You have read 6 parts of shop.py in a row" in answers[6]
    # The search shows the function that it found, and after it the file can be read again.
    assert "def total_9(self):" in answers[7] and "return step_9_0" in answers[7]
    assert "shop.py, lines" in answers[8]


def test_a_lock_file_is_searched_and_not_read(investigate: Investigate) -> None:
    done = investigate(
        reading(path="uv.lock"),
        searching("pack41"),
        searching("pack41", path="uv.lock"),
        searching("nothing", path="settings.py"),
        reading(3, 9, "uv.lock"),
        reading(100, 110, "uv.lock"),
        reading(200, 210, "uv.lock"),
        suspect("H1"),
        turns=8,
    )
    whole, everywhere, entry, nothing, first, second, third = (
        json.loads(text)[0] for text in done.model.received[1:8]
    )
    assert "Call search_files with the name of a package" in whole
    assert everywhere == "(2 matches in uv.lock: give it as path to see them)"
    own, other = entry.split("\n\n")
    assert 'name = "pack41"\nversion = "41.0"' in own, "the entry of the package itself comes first"
    assert 'name = "pack40"' in other
    assert nothing == "settings.py does not contain 'nothing'."
    assert "uv.lock, lines" in first and "uv.lock, lines" in second, "the original can still be read"
    assert "Call search_files" in third


def test_what_was_forgotten_can_be_read_again(investigate: Investigate) -> None:
    look = ToolCall("one", "read_file", {"path": "long.txt"})
    done = investigate(
        together(look),
        replace(together(replace(look, id="two")), forgotten=("one",)),
        together(replace(look, id="three")),
        suspect("H1"),
        turns=4,
    )
    texts = [json.loads(text)[0] for text in done.model.received[1:4]]
    assert ["line 7;" in text for text in texts] == [True, True, False]
    assert done.refusals() == []


def test_an_observation_can_show_what_a_change_does(investigate: Investigate) -> None:
    def seeing(command: str, **more: str) -> ToolCall:
        return replace(looking(command), arguments={**(looking(command).arguments or {}), **more})

    done = investigate(
        suspect("H1", "H2"),
        together(change("H1", edit("SIZE = 2"))),
        together(seeing("cat settings.py"), seeing("cat settings.py", builds_on="exp1")),
        claim(None, "exp1", conclusion="no_diagnosis"),
        table={"cat settings.py": (0, "SIZE = 2\n")},
    )
    plain, changed = json.loads(done.model.received[3])
    assert "without any of your changes" in plain and "With the changes of exp1." in changed
    assert done.ran == ["exp1", "exp2", "exp3"], "they are different experiments"
    action = done.found.experiments[2].experiment.proposal.action
    assert isinstance(action, Observe) and [change.kind for change in action.changes] == ["edit"]
    assert "look with the changes of exp1: cat settings.py" in " ".join(done.screen.split())


def test_a_long_list_of_files_is_folded() -> None:
    languages = [f"src/locale/{name}/LC/app.po" for name in "abcdefghijklmnop"]
    pages = [f"docs/{n}.md" for n in range(20)]
    listed = list_files(sorted(["README.md", "src/app.py", *languages, *pages]))
    assert listed == [
        "README.md",
        "docs/*.md (20 files, such as docs/0.md)",
        "src/app.py",
        "src/locale/*/LC/app.po (16 files, such as src/locale/a/LC/app.po)",
    ]


def test_settings_of_linters_are_left_out_of_a_toml_file() -> None:
    kept = """[project]
name = "x"
dependencies = [
  "a[b]>=1",
]
"""
    side = """classifiers = [
  "One :: Two",
]
urls.Home = "x"
"""
    end = """[tool.pytest.ini_options]
addopts = "-q"
[[tool.mine]]
a = 1"""
    text, without = essential(
        f'{kept}{side}[tool.ruff]\nlint.select = [\n  "[",\n]\n[tool.ruff.lint]\na = 1\n{end}'
    )
    assert text == kept + end
    assert without == "classifiers, urls, tool.ruff"
