"""The Diagnostic Agent's loop, with a fake model and without containers.

What the failing command does after a change comes from a small table. Everything else is real:
the policy, the budgets, the judging and the event store.
"""

import asyncio
from collections.abc import AsyncIterator, Callable, Iterator, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import pytest

from newcomer.investigate import agent as agent_module
from newcomer.investigate.agent import MAX_BAD_TURNS, MAX_REJECTED_CLAIMS, diagnose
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
        code, output = self.table.get(key, (1, FAILURE))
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
        rounds: int = 6,
        turns: int = 30,
        experiments: int = 12,
        seconds: float = 60,
        wait: float = 0,
        cancel_after: float | None = None,
        broken: Exception | None = None,
    ) -> Investigated:
        model = FakeProvider(*replies)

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
            made.table, made.ran, made.wait = table or {}, ran, wait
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
                output = store.save_output("inv", "run1-target", FAILURE)
                original = fingerprint("run1-target", output, 1, truncated=False)
                task = asyncio.ensure_future(
                    diagnose(
                        model,
                        Baseline(repo, profile_repo(repo), CONTRACT, "base", original),
                        Run(number=1, status="failed", fingerprint=original),
                        recorder,
                        budget=ExperimentBudget(max_experiments=experiments, total_seconds=seconds),
                        agent_budget=AgentBudget(max_rounds=rounds, max_turns=turns),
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


def claim(name: str | None, *evidence: str, conclusion: str = "diagnosis") -> Turn:
    return call(
        "finish",
        conclusion=conclusion,
        hypothesis_id=name or "",
        explanation="Because.",
        evidence=list(evidence),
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
    assert [state.status for state in done.found.hypotheses] == ["intervention_validated", "refuted"]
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
    assert (states["H1"].status, states["H1"].abandoned) == ("refuted", "it still fails")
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
    assert [state.status for state in done.found.hypotheses] == ["intervention_validated", "refuted"]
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
        claim(None, "exp1", conclusion="blocked"),
        table={"cat settings.py": (0, "SIZE = 0\n")},
    )
    assert "Test a cause with test_change first" in done.refusals()[0]
    assert done.diagnosis and done.diagnosis.outcome == "blocked"
    assert exit_code(done.found) == 4
    assert "intervention_validated" not in [state.status for state in done.found.hypotheses]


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
    assert "H1 is only refuted" in unproven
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
    assert any("Ignored: why. read_file only has: path, first_line." in text for text in done.model.received)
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
    assert "All 1 rounds of experiments are used" in done.refusals()[0]
    assert done.ran == ["exp1"]


def test_the_number_of_experiments_counts_within_a_round(investigate: Investigate) -> None:
    done = investigate(
        suspect("H1", "H2"),
        together(change("H1", edit("SIZE = -1")), change("H2", edit("SIZE = -2"))),
        claim(None, "exp1", conclusion="no_diagnosis"),
        experiments=1,
    )
    assert "All experiments of the budget are used" in done.refusals()[0]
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


def test_a_broken_laboratory_is_not_an_answer(investigate: Investigate) -> None:
    done = investigate(broken=RuntimeError("docker is gone"))
    assert done.diagnosis and done.diagnosis.outcome == "error"
    assert "docker is gone" in done.diagnosis.reason


# --- What the model is told ---


def test_the_first_message_is_enough_to_begin_and_no_more(investigate: Investigate) -> None:
    done = investigate(claim(None, conclusion="blocked"), *[claim(None, "run1-target", conclusion="blocked")])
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
