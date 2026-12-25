"""From a diagnosis to a verified patch, with a fake model and a table instead of containers.

The policy, the attempts, the hand-over and the event store are real. Real verifications are in
tests/docker/test_repair.py.
"""

import asyncio
import json
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from newcomer.investigate import repair as repair_module
from newcomer.investigate.commands import Recorder
from newcomer.investigate.experiments import Baseline
from newcomer.investigate.fingerprint import fingerprint
from newcomer.investigate.profile import profile_repo
from newcomer.investigate.repair import repair
from newcomer.investigate.repair_prompts import REPAIRER, TOOLS
from newcomer.investigate.report import (
    exit_code,
    final_outcome,
    history,
    render_history,
    render_terminal,
    render_trace,
    to_json,
)
from newcomer.investigate.schemas import (
    Conclusion,
    Diagnosis,
    DiagnosisClaim,
    Experiment,
    ExperimentBudget,
    ExperimentResult,
    Hypothesis,
    Investigation,
    Proposal,
    RepairBudget,
    ReproductionSpec,
    Run,
    SuiteComparison,
    SuiteCounts,
    SuiteRun,
    Timing,
    Verdict,
)
from newcomer.investigate.store import EventStore, read_investigation
from newcomer.investigate.verify import Verifier, _Verification
from newcomer.models.types import ModelError, Turn
from newcomer.repo.frozen import freeze_repo
from newcomer.sandbox.slots import SandboxSlots, SlotPlan
from newcomer.sandbox.types import SandboxLimits
from tests.fakes import FakeProvider, Reply, call
from tests.helpers import make_repo

FILES = {
    "app.py": "import settings\n\nprint(1 / settings.SIZE)\n",
    "settings.py": "SIZE = 0\nNAME = 'x'\n",
    "requirements.txt": "rich>=13\n",
    "tests/test_app.py": "def test_app():\n    assert True\n",
}
CONTRACT = ReproductionSpec(
    setup=("pip install -r requirements.txt",), command="python app.py", regression=("pytest",),
    timeout_seconds=9,
)  # fmt: skip
EDIT = {"kind": "edit", "path": "settings.py", "old": "SIZE = 0", "new": "SIZE = 1"}
PACKAGE = {"kind": "package", "language": "python", "name": "rich", "version": "13.9.4"}
Table = Mapping[str, tuple[Verdict, str]]
"""The verdict for a patch, by the new text of its last edit."""


def fix(new: str, path: str = "requirements.txt", old: str = "rich>=13") -> Turn:
    return call("propose_repair", explanation="Because.", edits=[{"path": path, "old": old, "new": new}])


Repaired = tuple[Investigation, FakeProvider, str, str]
Go = Callable[..., Repaired]


@pytest.fixture
def go(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Go:
    root = make_repo(tmp_path / "repo", FILES)

    def run(
        *replies: Reply,
        change: Sequence[Mapping[str, str]] = (PACKAGE,),
        table: Table | None = None,
        diagnosis: str = "intervention_validated",
        worked: bool = True,
        attempts: int = 3,
        accept: tuple[str, ...] = (),
    ) -> Repaired:
        contract = CONTRACT.model_copy(update={"acceptance": accept})
        model = FakeProvider(*replies)

        class TableVerifier(Verifier):
            async def _verify(self, work: _Verification) -> tuple[Verdict, str]:
                edits = work.candidate.proposal.edits
                if violations := self.policy.check_repair(edits):
                    return self._refused(work, violations)
                return (table or {}).get(edits[-1].new, ("rejected", "The original failure is still there."))

        async def open_verifier(baseline: Baseline, recorder: Recorder, *, limits: Any, log: Any) -> Verifier:
            return TableVerifier(baseline, recorder, SandboxSlots(SlotPlan(1, 1024), limits), log)

        monkeypatch.setattr(repair_module, "open_verifier", open_verifier)
        with EventStore(tmp_path / "db") as store, freeze_repo(root) as repo:
            recorder = Recorder(store, "inv")
            recorder.record("investigation_started", repo="repo", snapshot_sha256=repo.sha256, notes=[])
            recorder.record("contract_frozen", contract=contract, sha256=contract.sha256, given=[])
            output = store.save_output("inv", "run1-target", "ZeroDivisionError: division by zero\n")
            original = fingerprint("run1-target", output, 1, truncated=False)
            _record_diagnosis(recorder, change, diagnosis, worked)
            baseline = Baseline(repo, profile_repo(repo), contract, "base", original)
            asyncio.run(
                repair(
                    model, baseline, Run(number=1, status="failed", fingerprint=original), recorder,
                    budget=RepairBudget(max_attempts=attempts), limits=SandboxLimits(), log=print,
                )
            )  # fmt: skip
            recorder.record("finished", conclusion=Conclusion(outcome="reproduced", reason="Twice."))
            found = read_investigation(store, "inv")
            assert found.repair_outcome, "however it ends, there must be a recorded outcome"
            return found, model, " ".join(render_terminal(found).split()), render_trace(store, found)

    return run


def _record_diagnosis(
    recorder: Recorder, change: Sequence[Mapping[str, str]], outcome: str, worked: bool
) -> None:
    recorder.record(
        "hypothesis_proposed",
        hypothesis=Hypothesis(id="H1", statement="SIZE is wrong", category="configuration"),
    )
    proposal = Proposal.model_validate(
        {
            "hypothesis_id": "H1",
            "action": {"kind": "intervene", "changes": list(change)},
            "expectation": {"kind": "target", "result": "passes"},
        }
    )
    recorder.record(
        "experiment_scheduled",
        experiment=Experiment(
            id="exp1", proposal=proposal, snapshot_sha256="s", prepared_image_id="p", contract_sha256="c",
            budget=ExperimentBudget(),
        ),
    )  # fmt: skip
    now = datetime.now(UTC)
    result = ExperimentResult(
        experiment_id="exp1", hypothesis_id="H1", reason="",
        outcome="target_passes" if worked else "original_failure",
        prediction="met" if worked else "contradicted",
        timing=Timing(queued_at=now, finished_at=now, queue_seconds=0, run_seconds=0),
    )  # fmt: skip
    recorder.record("experiment_completed", experiment="exp1", result=result)
    if worked:
        recorder.record(
            "hypothesis_status_updated", hypothesis="H1", before="proposed", status="intervention_validated",
            reason="exp1", because_of="exp1",
        )  # fmt: skip
    claimed = outcome in ("intervention_validated", "evidence_supported")
    claim = DiagnosisClaim(conclusion="diagnosis", hypothesis_id="H1", explanation="It is zero.")
    diagnosis = Diagnosis.model_validate(
        {"outcome": outcome, "reason": "R.", "claim": claim if claimed else None}
    )
    recorder.record("diagnosis_recorded", diagnosis=diagnosis, usage={})


def verdicts(found: Investigation) -> list[str]:
    return [state.result.verdict if state.result else "unfinished" for state in found.repairs]


def test_validated_edits_become_the_patch_without_the_model(go: Go) -> None:
    found, model, screen, trace = go(change=[EDIT], table={"SIZE = 1": ("verified", "All good.")})
    assert found.repair_outcome and found.repair_outcome.outcome == "verified"
    assert model.received == []
    candidate = found.repairs[0].candidate
    assert (candidate.source, candidate.based_on) == ("experiment", "exp1")
    assert [edit.model_dump() for edit in candidate.proposal.edits] == [EDIT]
    assert found.hypotheses[0].status == "repair_verified"
    ended = final_outcome(found)
    assert (ended.result, ended.verified, ended.needs_review) == ("verified", True, False)
    assert exit_code(found) == 0
    assert "[x] What worked before still works" in screen and "without asking the model: exp1" in screen
    assert "H1, exp1: its edits are the patch" in trace


def test_a_temporary_change_needs_the_model(go: Go) -> None:
    found, model, screen, _ = go(
        fix("rich==13.9.4"), table={"rich==13.9.4": ("target_resolved", "No tests.")}
    )
    told = model.received[0]
    for text in ("rich 13.9.4", "no longer exists", "It is zero.", "rich>=13", "ZeroDivisionError", "pytest"):
        assert text in told
    assert found.repairs[0].candidate.source == "model"
    assert found.repair_outcome and found.repair_outcome.outcome == "target_resolved"
    assert exit_code(found) == 3
    assert "the patch may still be wrong: review it" in screen
    assert found.hypotheses[0].status == "target_resolved" and "repair verified" not in screen
    ended = final_outcome(found)
    assert (ended.result, ended.verified, ended.needs_review) == ("target_resolved", False, True)
    assert (ended.exit_code, ended.candidate_id) == (3, "fix1")
    assert "No checks of the behavior (--accept)" in screen
    assert "[ ] What worked before still works (nothing that passed before could show it)" in screen
    assert found.repairer and found.repairer.input_tokens == 100


@pytest.mark.parametrize("verdict", ["verified", "target_resolved"])
def test_partial_evidence_is_shown_and_old_records_are_not_judged_again(
    go: Go, tmp_path: Path, verdict: str
) -> None:
    """Until stage 5.3, tests that were compared only by number were enough for verified."""
    go(change=[EDIT], table={"SIZE = 1": ("target_resolved", "No tests.")})
    with EventStore(tmp_path / "db") as store:
        event = next(e for e in store.events("inv") if e.type == "verification_finished")
        run = SuiteRun(
            command="python -m unittest", execution_id="x", exit_code=0, level="counts",
            counts=SuiteCounts(passed=7),
        )  # fmt: skip
        suite = SuiteComparison(
            command=run.command, before=run, after=run, reason="As many.",
            result="kept" if verdict == "verified" else "unproven",
        )  # fmt: skip
        result = {**dict(event.data["result"]), "verdict": verdict, "suites": [suite.model_dump()]}  # type: ignore[arg-type]
        store.append("inv", "verification_finished", {"repair": "fix1", "result": result})
        ended = {"outcome": verdict, "reason": "Because.", "candidate_id": "fix1", "attempts": 1}
        store.append("inv", "repair_ended", {"repair_outcome": ended, "usage": {}})
        found = read_investigation(store, "inv")
    outcome, screen = final_outcome(found), " ".join(render_terminal(found).split())
    assert (outcome.result, outcome.verified, outcome.exit_code) == (
        verdict, verdict == "verified", 0 if verdict == "verified" else 3,
    )  # fmt: skip
    assert "python -m unittest: 7 passed -> 7 passed" in screen
    if verdict == "verified":
        assert "judged by an older rule" in outcome.note and outcome.note in screen
    else:
        assert outcome.note == "" and "(shown only in part: see Before/now below)" in screen


def test_the_history_and_the_json_say_the_same(go: Go, tmp_path: Path) -> None:
    go(fix("rich==13.9.4"), table={"rich==13.9.4": ("target_resolved", "No tests.")})
    with EventStore(tmp_path / "db") as store:
        store.append("later", "investigation_started", {"repo": "b", "snapshot_sha256": "s", "notes": []})
        later, first = history(store)
        exported = json.loads(to_json(store, read_investigation(store, "inv"), tmp_path / "patches"))
    assert (later.id, later.result, later.verified) == ("later", "unfinished", False)
    assert (first.id, first.command, first.result, first.verified) == (
        "inv", "python app.py", "target_resolved", False,
    )  # fmt: skip
    assert "target resolved" in render_history([later, first])
    assert exported["outcome"]["verified"] is False and exported["outcome"]["needs_review"] is True
    assert '"verified"' not in json.dumps(exported).replace('"verified": false', "")


def test_a_rejection_goes_back_to_the_model(go: Go) -> None:
    found, model, screen, trace = go(
        fix("rich==1"),
        fix("rich==1"),
        fix("rich==13.9.4"),
        table={"rich==1": ("rejected", "It broke test_app."), "rich==13.9.4": ("verified", "All good.")},
    )
    assert verdicts(found) == ["rejected", "verified"]
    assert "RESULT OF fix1: rejected. It broke test_app." in model.received[1]
    assert "Attempts left: 2" in model.received[1]
    assert "fix1 was exactly this" in model.received[2], "it costs no attempt"
    assert found.repair_outcome and found.repair_outcome.candidate_id == "fix2"
    assert "after fix1: rejected" in trace and "Repair verified" in screen


def test_edits_that_break_something_go_to_the_model(go: Go) -> None:
    found, model, _, _ = go(
        fix("SIZE = 2", "settings.py", "SIZE = 0"),
        change=[EDIT],
        table={"SIZE = 1": ("rejected", "It broke test_app."), "SIZE = 2": ("verified", "All good.")},
    )
    assert "RESULT OF fix1: rejected. It broke test_app." in model.received[0]
    assert [state.candidate.source for state in found.repairs] == ["experiment", "model"]
    assert exit_code(found) == 0


def test_the_attempts_are_limited_and_the_diagnosis_stays(go: Go) -> None:
    found, _, screen, _ = go(fix("rich==1"), fix("rich==2"), attempts=2)
    assert found.repair_outcome and found.repair_outcome.outcome == "budget_exhausted"
    assert (found.repair_outcome.attempts, found.repair_outcome.candidate_id) == (2, "")
    assert found.diagnosis and found.diagnosis.outcome == "intervention_validated"
    assert found.hypotheses[0].status == "intervention_validated"
    assert exit_code(found) == 1
    assert "Cause found, but no repair was verified. All 2 attempts were used." in screen
    assert "[ ] Failure gone" in screen and "It is zero." in screen


def test_tests_are_protected_and_bad_calls_cost_no_attempt(go: Go) -> None:
    found, model, _, _ = go(
        call("run_command", command="ls"),
        fix("x", "none.py", "y"),
        call("read_file", path="app.py"),
        fix("rich==1", old="no such text"),
        call("propose_repair", explanation="Because.", edits=[], verdict="verified"),
        fix("assert 1", "tests/test_app.py", "assert True"),
        call("give_up", reason="Nothing helps."),
    )
    for text, told in zip(
        ("no tool 'run_command'", "no file 'none.py'", "settings.SIZE", "occurs 0 times", "at least 1 item",
         "may not be changed"),
        model.received[1:], strict=True,
    ):  # fmt: skip
        assert text in told
    assert verdicts(found) == ["rejected"]
    assert found.repairs[0].result and found.repairs[0].result.violations
    assert found.repair_outcome and found.repair_outcome.outcome == "not_repaired"
    assert "Nothing helps." in found.repair_outcome.reason


def test_without_a_supported_diagnosis_nothing_is_repaired(go: Go) -> None:
    found, model, _, _ = go(diagnosis="inconclusive", worked=False)
    assert found.repair_outcome and found.repair_outcome.outcome == "not_started"
    assert (model.received, found.repairs, exit_code(found)) == ([], (), 5)


def test_a_validated_change_is_repaired_even_if_the_agent_never_finished(go: Go) -> None:
    found, _, _, _ = go(
        change=[EDIT], diagnosis="budget_exhausted", table={"SIZE = 1": ("verified", "All good.")}
    )
    assert found.repair_outcome and found.repair_outcome.outcome == "verified"
    assert "SIZE is wrong" in found.repairs[0].candidate.proposal.explanation


def test_an_observation_alone_leaves_the_repair_to_the_model(go: Go) -> None:
    _, model, _, _ = go(call("give_up", reason="No."), diagnosis="evidence_supported", worked=False)
    assert "your repair is the first real test" in model.received[0]
    assert "CHANGES THAT DID NOT WORK" in model.received[0]


def test_a_model_that_breaks_is_an_error(go: Go) -> None:
    def broken(message: object) -> Turn:
        raise ModelError("the server is gone")

    found, _, _, _ = go(broken)
    assert found.repair_outcome and found.repair_outcome.outcome == "error"
    assert exit_code(found) == 2


def test_the_repairer_has_no_way_to_decide_or_run_anything() -> None:
    fields = {name for tool in TOOLS for name in tool.parameters["properties"]}
    assert fields == {
        "path",
        "first_line",
        "last_line",
        "text",
        "output_id",
        "explanation",
        "edits",
        "reason",
    }
    from tests.broken_answers import ANSWERS, REPAIRS

    told = (REPAIRER + str(TOOLS)).lower()
    hints = [answer.folder for answer in ANSWERS] + ["werkzeug", "dateutil", "cgi", "csv", "cache", "round"]
    hints += [new.strip().lower() for edits in REPAIRS.values() for _, _, new in edits]
    assert not [hint for hint in hints if hint in told]


def test_the_repairer_learns_that_there_are_checks_but_not_which(go: Go) -> None:
    check = "python -c 'import settings; assert settings.SIZE == 7'"
    found, model, screen, _ = go(
        fix("rich==13.9.4"), table={"rich==13.9.4": ("verified", "All good.")}, accept=(check,)
    )
    assert "The user's own checks of the behavior: 1." in model.received[0]
    assert "== 7" not in "".join(model.received)
    assert found.contract and found.contract.acceptance == (check,)
    assert "[x] Your checks of the behavior pass: 1" in screen
