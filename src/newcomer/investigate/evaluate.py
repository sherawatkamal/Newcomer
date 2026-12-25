"""Decides what an experiment showed. Pure functions: the same records always give the same answer."""

from collections.abc import Callable, Collection, Mapping, Sequence

from newcomer.investigate.fingerprint import compare
from newcomer.investigate.schemas import (
    Comparison,
    DiagnosisClaim,
    DiagnosisOutcome,
    Evidence,
    EvidenceRef,
    Execution,
    ExpectedMatch,
    ExperimentOutcome,
    ExperimentResult,
    Failure,
    Fingerprint,
    HypothesisStatus,
    OutputExpectation,
    Prediction,
    Proposal,
    TargetExpectation,
)

COULD_NOT_RUN = {
    "not_applied", "timed_out", "resource_limit", "invalid", "infrastructure_error",
    "budget_exhausted", "duplicate", "cancelled",
}  # fmt: skip
"""Outcomes that say nothing about a hypothesis."""


def judge_target(
    execution: Execution,
    found: Fingerprint | None,
    expected: ExpectedMatch | None,
    original: Fingerprint,
    edited: Collection[str] = (),
) -> tuple[ExperimentOutcome, str, Comparison | None]:
    """What the failing command did after a change. `edited` are the files we changed ourselves."""
    if execution.timed_out:
        return "timed_out", "The failing command took too long, so it neither passed nor failed.", None
    if execution.exit_code == 0:
        return "target_passes", "The failing command passes after the change.", None
    assert found
    comparison = compare(original, _with_original_lines(original, found, edited))
    if comparison.result == "same":
        return "original_failure", "The original failure is still there.", comparison
    if comparison.result == "uncertain":
        reason = f"It fails, but we can't tell if it is the original failure. {comparison.reason}"
        return "insufficient_evidence", reason, comparison
    if expected and expected.found == "in_failure":
        reason = f"The expected error is still there, but something else changed. {comparison.reason}"
        return "insufficient_evidence", reason, comparison
    return "different_failure", f"It fails in another way than before. {comparison.reason}", comparison


def _with_original_lines(original: Fingerprint, found: Fingerprint, edited: Collection[str]) -> Fingerprint:
    """An edit moves the lines below it. In a file we edited, another line number means nothing."""
    before = {failure.test: failure.location for failure in original.failures}

    def fix(failure: Failure) -> Failure:
        old, new = before.get(failure.test), failure.location
        if old and new and new.path in edited and (old.path, old.function) == (new.path, new.function):
            return failure.model_copy(update={"location": old})
        return failure

    return found.model_copy(update={"failures": tuple(fix(failure) for failure in found.failures)})


def judge_output(
    expectation: OutputExpectation, execution: Execution, output: str
) -> tuple[ExperimentOutcome, Prediction, str]:
    """What an observation showed, compared with what it should show."""
    if execution.timed_out:
        return "timed_out", "undecided", "The observation took too long."
    if execution.exit_code in (126, 127) and expectation.exit_code != execution.exit_code:
        return "insufficient_evidence", "undecided", "The observation itself could not run."
    if expectation.exit_code not in (None, execution.exit_code):
        reason = f"The exit code is {execution.exit_code}, not {expectation.exit_code}."
        return "observed", "contradicted", reason
    if expectation.lacks and expectation.lacks in output:
        return "observed", "contradicted", f"The output contains {expectation.lacks!r}."
    missing = expectation.contains and expectation.contains not in output
    if execution.truncated and (missing or expectation.lacks):
        reason = "The output was too long to keep, and the text may be in the part that is gone."
        return "insufficient_evidence", "undecided", reason
    if missing:
        return "observed", "contradicted", f"The output doesn't contain {expectation.contains!r}."
    return "observed", "met", "The observation came out as predicted."


def check_prediction(
    expectation: TargetExpectation, outcome: ExperimentOutcome, error_found: bool
) -> tuple[Prediction, str]:
    """A prediction is contradicted only by what is certain.

    If the command passes, the original failure is gone. If the original failure is there, it isn't.
    A different failure decides neither: it may be progress, or only hide the original one.
    """
    if outcome not in ("target_passes", "original_failure", "different_failure"):
        return "undecided", "This says nothing about the prediction."
    predicted = {"passes": "target_passes"}.get(expectation.result, expectation.result)
    if outcome == predicted:
        if expectation.error and not error_found:
            return "undecided", f"It fails differently, as predicted, but without {expectation.error!r}."
        return "met", "This is what was predicted."
    if outcome == "different_failure":
        return "undecided", (
            "A different failure may be progress or may hide the original one, so it doesn't decide the "
            "prediction. It isn't a repair."
        )
    if outcome == "target_passes" and expectation.result == "different_failure":
        return "undecided", "The original failure is gone, but not in the way that was predicted."
    return "contradicted", "The opposite was predicted."


def hypothesis_status(
    results: Sequence[tuple[Proposal, ExperimentResult]],
) -> tuple[HypothesisStatus, str]:
    """From all its experiments together, so that the order in which they finish doesn't matter."""
    valid = [(p, r) for p, r in results if r.outcome not in COULD_NOT_RUN]
    removed = [
        r.experiment_id
        for p, r in valid
        if r.outcome == "target_passes" and r.prediction == "met" and p.action.kind == "intervene"
    ]
    against = [r.experiment_id for _, r in valid if r.prediction == "contradicted"]
    support = [r.experiment_id for _, r in valid if r.prediction == "met"]
    if removed:
        reason = f"The predicted change removed the failure in {', '.join(removed)}. Other changes might too."
        if against:
            reason += f" But {', '.join(against)} came out against the prediction."
        return "intervention_validated", reason
    if against:
        return "refuted", f"{', '.join(against)} came out against the prediction."
    if support:
        return "supported", f"{', '.join(support)} came out as predicted."
    return "proposed", "No experiment has decided anything yet."


def judge_claim(
    claim: DiagnosisClaim,
    statuses: Mapping[str, HypothesisStatus],
    results: Sequence[tuple[Proposal, ExperimentResult]],
    is_saved_output: Callable[[str], bool],
) -> tuple[DiagnosisOutcome | None, str]:
    """The outcome of an investigation that the model wants to end, or None and what is missing.

    The model's explanation counts for nothing here. Only experiments do.
    """
    done = {result.experiment_id: (proposal, result) for proposal, result in results}
    unknown = [name for name in claim.evidence if name not in done and not is_saved_output(name)]
    if unknown:
        return None, f"There is no experiment or output called {', '.join(unknown)}. Cite ids that you saw."
    if claim.conclusion == "no_diagnosis":
        return "inconclusive", "The agent found no explanation that its experiments support."
    if not claim.evidence:
        return None, "Cite the ids of the experiments or outputs that show it, in evidence."
    if claim.conclusion == "blocked":
        return "blocked", "The agent says that something it needs isn't available here."
    name = claim.hypothesis_id
    if name is None or name not in statuses:
        return None, f"There is no hypothesis {name}. Yours are: {', '.join(statuses) or 'none'}."
    status = statuses[name]
    if status not in ("intervention_validated", "supported"):
        return None, f"{name} is only {status}. No experiment came out in its favor."
    own = [
        result.experiment_id
        for proposal, result in results
        if proposal.hypothesis_id == name
        and result.prediction == "met"
        and (status == "supported" or result.outcome == "target_passes")
    ]
    if not set(own) & set(claim.evidence):
        return None, f"The evidence for {name} must include one of these experiments: {', '.join(own)}."
    if status == "supported":
        return "evidence_supported", (
            f"Observations came out as {name} predicts, but no change removed the failure."
        )
    return "intervention_validated", (
        f"The change that {name} calls for removed the original failure, as predicted. This is strong "
        "evidence, not proof of a unique root cause, and not a verified repair."
    )


def last_line(execution: Execution, output: str, containing: str = "") -> EvidenceRef | None:
    """Points at the last line with this text, or at the last line that isn't empty."""
    lines = output.split("\n")
    for number in range(len(lines), 0, -1):
        line = lines[number - 1]
        if line.strip() and containing in line:
            return EvidenceRef(
                execution_id=execution.id, first_line=number, last_line=number, text=line[:500]
            )
    return None


def target_evidence(execution: Execution, output: str, found: Fingerprint | None) -> tuple[Evidence, ...]:
    if execution.exit_code == 0 or not found or not found.failures:
        how = "took too long" if execution.timed_out else f"exit code {execution.exit_code}"
        return (
            Evidence(source="target", summary=f"Failing command: {how}", ref=last_line(execution, output)),
        )
    return tuple(
        Evidence(
            source="target",
            summary=" ".join(f"{f.test} {f.error_type}: {f.message}".split())[:300],
            ref=f.evidence,
        )
        for f in found.failures[:5]
    )
