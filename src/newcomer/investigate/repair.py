"""From a diagnosis to a verified patch.

A change that an experiment validated and that only edits files is already a patch, so it is
verified as it is. For anything else, a model writes one. The verifier decides about both in the same
way, and what it found goes back to the model, for a few attempts.
"""

import asyncio
import contextlib
import sqlite3
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from newcomer.investigate.commands import Recorder
from newcomer.investigate.experiments import Baseline
from newcomer.investigate.repair_prompts import REPAIRER, TOOLS
from newcomer.investigate.report import describe_change
from newcomer.investigate.schemas import (
    Edit,
    ExperimentState,
    HypothesisState,
    Intervene,
    Investigation,
    RepairBudget,
    RepairEnd,
    RepairOutcome,
    RepairProposal,
    Run,
    VerificationResult,
    reasons,
)
from newcomer.investigate.store import read_investigation
from newcomer.investigate.tool_loop import MAX_SHOWN, Refused, Stopped, ToolLoop, Usage, text_of
from newcomer.investigate.verdict import compare_environments
from newcomer.investigate.verify import Verifier, open_verifier
from newcomer.models.types import ContextFullError, ModelError, Provider
from newcomer.sandbox.types import SandboxLimits

ACCEPTED = ("verified", "target_resolved")
MAX_FILES_SHOWN = 4
LINES_BEFORE = 40


@dataclass(frozen=True)
class Handoff:
    """What the repair starts from. All of it was decided by our code, except the explanation."""

    hypothesis: HypothesisState
    explanation: str
    """The model's words, if our code accepted its claim."""
    worked: ExperimentState | None
    """The experiment whose change removed the failure. None if there are only observations."""

    @property
    def edits(self) -> tuple[Edit, ...]:
        """The change as a patch, if all of it is in files that git tracks."""
        changes = _changes(self.worked) if self.worked else ()
        edits = tuple(change for change in changes if isinstance(change, Edit))
        return edits if len(edits) == len(changes) else ()


def choose(found: Investigation) -> Handoff | None:
    """The diagnosis to repair: the one that was accepted, or one that an experiment validated."""
    diagnosis = found.diagnosis
    validated = [state for state in found.hypotheses if state.status == "intervention_validated"]
    claim = diagnosis.claim if diagnosis else None
    if diagnosis and claim and diagnosis.outcome in ("intervention_validated", "evidence_supported"):
        state = next(one for one in found.hypotheses if one.hypothesis.id == claim.hypothesis_id)
    elif validated:
        # The agent never got to say it, for example because its time was up. The experiment stands.
        state, claim = validated[0], None
    else:
        return None
    worked = [
        one
        for one in found.experiments
        if one.experiment.proposal.hypothesis_id == state.hypothesis.id
        and one.result
        and (one.result.outcome, one.result.prediction) == ("target_passes", "met")
    ]
    # A change of files alone can be kept as it is. Among equals, the smallest.
    worked.sort(key=lambda one: (any(c.kind != "edit" for c in _changes(one)), len(_changes(one))))
    return Handoff(
        state, claim.explanation if claim else state.hypothesis.statement, worked[0] if worked else None
    )


async def repair(
    provider: Provider,
    baseline: Baseline,
    run: Run,
    recorder: Recorder,
    *,
    budget: RepairBudget,
    limits: SandboxLimits,
    log: Callable[[str], None],
) -> RepairOutcome:
    """Always ends with a recorded outcome, also when it is cancelled or something breaks."""
    usage = Usage()
    attempts: list[VerificationResult] = []

    def end(outcome: RepairEnd, reason: str) -> RepairOutcome:
        accepted = next((one.candidate_id for one in attempts if one.verdict in ACCEPTED), "")
        ended = RepairOutcome(outcome=outcome, reason=reason, candidate_id=accepted, attempts=len(attempts))
        recorder.record("repair_ended", repair_outcome=ended, usage=usage.record(provider))
        log(f"Repair: {outcome.replace('_', ' ')}. {reason}")
        return ended

    found = read_investigation(recorder.store, recorder.id)
    handoff = choose(found)
    if handoff is None:
        return end("not_started", "There is no diagnosis that the experiments support.")
    assert found.diagnosis
    recorder.record(
        "repair_started",
        diagnosis=found.diagnosis.outcome,
        hypothesis=handoff.hypothesis.hypothesis.id,
        status=handoff.hypothesis.status,
        based_on=handoff.worked.experiment.id if handoff.worked else "",
        reuses_edits=bool(handoff.edits),
        budget=budget,
        model=provider.settings,
    )
    timer = asyncio.timeout(budget.total_seconds)
    try:
        async with timer:
            verifier = await open_verifier(baseline, recorder, limits=limits, log=log)
            if handoff.edits:
                assert handoff.worked
                log(f"Repair: {handoff.worked.experiment.id} only edited files, so its change is the patch")
                proposal = RepairProposal(
                    explanation=handoff.explanation,
                    hypothesis_id=handoff.hypothesis.hypothesis.id,
                    edits=handoff.edits,
                )
                attempts.append(
                    await verifier.check(proposal, "experiment", based_on=handoff.worked.experiment.id)
                )
            if not _settled(attempts, verifier, budget):
                await _Repairer(
                    provider=provider, baseline=baseline, run=run, recorder=recorder, usage=usage, log=log,
                    max_turns=budget.max_turns, max_tokens=budget.max_tokens,
                    max_tool_calls=budget.max_tool_calls, handoff=handoff, verifier=verifier,
                    attempts=attempts, budget=budget, found=found,
                ).converse()  # fmt: skip
    except asyncio.CancelledError:
        end("cancelled", "It was stopped before it finished.")
        raise
    except _GaveUp as given_up:
        return end("not_repaired", f"The Repairer gave up: {given_up}")
    except Stopped as stop:
        return end("budget_exhausted" if stop.outcome == "budget_exhausted" else "error", str(stop))
    except ContextFullError as error:
        return end("budget_exhausted", str(error))
    except ModelError as error:
        return end("error", f"The model failed: {error}")
    except sqlite3.Error:
        raise  # nothing can be saved any more
    except (RuntimeError, OSError) as error:  # a TimeoutError is an OSError too
        if timer.expired():
            minutes = f"{budget.total_seconds / 60:g} minutes"
            return end("budget_exhausted", f"The {minutes} for the repair were over.")
        return end("error", f"The repair broke: {error or type(error).__name__}")

    last = attempts[-1]
    if last.verdict in ACCEPTED:
        return end("verified" if last.verdict == "verified" else "target_resolved", last.reason)
    if last.verdict == "error" or verifier.unusable:
        return end("error" if last.verdict == "error" else "not_repaired", last.reason)
    return end(
        "budget_exhausted",
        f"All {budget.max_attempts} attempts were used. The last was {last.verdict}: {last.reason}",
    )


def _settled(attempts: Sequence[VerificationResult], verifier: Verifier, budget: RepairBudget) -> bool:
    """Whether another attempt is useless or not allowed."""
    if not attempts:
        return False
    return (
        attempts[-1].verdict in (*ACCEPTED, "error")
        or bool(verifier.unusable)
        or len(attempts) >= budget.max_attempts
    )


class _GaveUp(Exception):
    pass


@dataclass(kw_only=True)
class _Repairer(ToolLoop):
    who = "Repairer"
    system = REPAIRER
    tools = TOOLS
    last_tool = "give_up"

    handoff: Handoff
    verifier: Verifier
    attempts: list[VerificationResult]
    budget: RepairBudget
    found: Investigation

    # --- Tools ---

    async def _propose_repair(self, arguments: dict[str, Any]) -> tuple[str, str]:
        try:
            proposal = RepairProposal.model_validate(
                {**arguments, "hypothesis_id": self.handoff.hypothesis.hypothesis.id}
            )
        except ValueError as error:
            raise Refused(f"{reasons(error)}.") from None
        tracked = {file.path for file in self.baseline.repo.files}
        if unknown := [edit.path for edit in proposal.edits if edit.path not in tracked]:
            raise Refused(
                f"There is no file {unknown[0]!r} in the project. You can only edit files that exist."
            )
        self._check_edits(proposal.edits)
        for state in read_investigation(self.recorder.store, self.recorder.id).repairs:
            if state.candidate.proposal.edits == proposal.edits:
                raise Refused(f"{state.candidate.id} was exactly this, and was not accepted.")
        based_on = self.handoff.worked.experiment.id if self.handoff.worked else ""
        result = await self.verifier.check(proposal, "model", based_on=based_on)
        self.attempts.append(result)
        self._progress()
        self.ended = _settled(self.attempts, self.verifier, self.budget)
        summary = f"{result.candidate_id} was {result.verdict.replace('_', ' ')}. {result.reason}"
        if self.ended:
            return summary, summary
        told = "\n".join([*self._what_happened(result), self._attempts_left()])
        self.recorder.record("repair_retried", after=result.candidate_id, verdict=result.verdict)
        return told, summary

    def _give_up(self, arguments: dict[str, Any]) -> tuple[str, str]:
        raise _GaveUp(str(arguments["reason"]))

    # --- What it is told ---

    def _attempts_left(self) -> str:
        return f"Attempts left: {self.budget.max_attempts - len(self.attempts)}."

    def _first_message(self) -> str:
        contract = self.baseline.contract
        parts = [
            *self._about_the_failure(),
            "",
            "THE CAUSE",
            f"Hypothesis: {self.handoff.hypothesis.hypothesis.statement}",
            f"Explanation, written by another model: {self.handoff.explanation}",
            *self._what_worked(),
            *self._what_did_not(),
            "",
            "WHAT WILL BE RUN WITH YOUR PATCH",
            f"Setup: {'; '.join(contract.setup) or 'none'}",
            f"Failing command, which must pass: {contract.command}",
            f"Must still work as before: {'; '.join(contract.regression) or 'nothing else'}",
            *self._about_the_checks(),
            *self._about_the_project(),
            *self._files_that_matter(),
        ]
        for result in self.attempts:
            parts += ["", *self._what_happened(result)]
        return "\n".join([*parts, "", self._attempts_left()])

    def _about_the_checks(self) -> list[str]:
        """That they exist, but not what they are: a patch must not be written to fit them."""
        if not (count := len(self.baseline.contract.acceptance)):
            return []
        return [
            f"The user's own checks of the behavior: {count}. You see one only if a repair of yours fails it."
        ]

    def _what_worked(self) -> list[str]:
        worked = self.handoff.worked
        if not worked:
            return [
                "",
                "No change has removed the failure yet. Observations support this cause, so your repair is "
                "the first real test of it.",
            ]
        parts = ["", f"THE CHANGE THAT WORKED ({worked.experiment.id})"]
        for change in _changes(worked):
            if isinstance(change, Edit):
                parts.append(f"edit of {change.path}, from:\n{change.old}\nto:\n{change.new}")
            else:
                parts.append(f"{_KIND[change.kind]}: {describe_change(change)}")
        if not self.handoff.edits:
            parts.append(
                "It was made only inside a container that no longer exists. Your repair must have the same "
                "effect through the files of the project."
            )
        if worked.environment and self.run.environment:
            _, differences, _ = compare_environments(self.run.environment, worked.environment, (), True)
            if differences:
                parts.append(f"What was installed changed like this: {'; '.join(differences[:30])}")
        return parts

    def _what_did_not(self) -> list[str]:
        lines = [
            f"{state.experiment.id}: {'; '.join(describe_change(c) for c in _changes(state))} => "
            f"{state.result.outcome}"
            for state in self.found.experiments
            if state.result
            and _changes(state)
            and state.result.outcome in ("original_failure", "different_failure", "not_applied")
        ]
        return ["", "CHANGES THAT DID NOT WORK", *lines[:6]] if lines else []

    def _files_that_matter(self) -> list[str]:
        """Where the change was made. The place of the failure and the dependencies are shown already."""
        worked = _changes(self.handoff.worked) if self.handoff.worked else ()
        places: dict[str, int] = {}
        for change in worked:
            if isinstance(change, Edit):
                before, _, _ = text_of(self.baseline.repo, change.path).partition(change.old)
                places.setdefault(change.path, before.count("\n") + 1)
        for failure in self.baseline.original.failures:
            if failure.location:
                places.setdefault(failure.location.path, failure.location.line)
        parts: list[str] = []
        for path, line in list(places.items())[:MAX_FILES_SHOWN]:
            # From the start if the place is near it, and otherwise from a little before the place.
            first = 1 if line <= LINES_BEFORE * 2 else line - LINES_BEFORE
            with contextlib.suppress(Refused):
                parts += ["", self._read_file({"path": path, "first_line": first})[0]]
        return parts

    def _what_happened(self, result: VerificationResult) -> list[str]:
        """The evidence of the verification, not a judgement about the idea."""
        candidate = next(
            state.candidate
            for state in read_investigation(self.recorder.store, self.recorder.id).repairs
            if state.candidate.id == result.candidate_id
        )
        parts = [f"RESULT OF {result.candidate_id}: {result.verdict}. {result.reason}", "Its edits were:"]
        parts += [f"- {describe_change(edit)}" for edit in candidate.proposal.edits]
        parts += [f"- {check.name}: {check.result}. {check.detail}" for check in result.checks]
        for suite in result.suites:
            parts += [f"Broken by it: {name}" for name in suite.regressions[:10]]
        if result.environment_differences:
            parts.append(f"Installed differently: {'; '.join(result.environment_differences[:10])}")
        # The output of the check that decided, or of the last command.
        bad = [check.execution_id for check in result.checks if check.result in ("failed", "unclear")]
        for name in list(dict.fromkeys(name for name in bad if name))[:2]:
            output = self.recorder.store.output(self.recorder.id, name) or ""
            parts += [f"Output of {name}:", self._shorten(output, name, MAX_SHOWN // 2)]
        return parts


_KIND = {"package": "installed package", "runtime": "used runtime", "variable": "environment variable"}


def _changes(state: ExperimentState) -> tuple[Any, ...]:
    action = state.experiment.proposal.action
    return action.changes if isinstance(action, Intervene) else ()
