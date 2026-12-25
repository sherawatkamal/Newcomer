"""What experiments may claim. Every rule of the plan's tables."""

from datetime import UTC, datetime
from itertools import permutations
from typing import Literal, cast

import pytest

from newcomer.investigate.evaluate import (
    check_prediction,
    hypothesis_status,
    judge_output,
    judge_target,
)
from newcomer.investigate.fingerprint import find_expected, fingerprint
from newcomer.investigate.schemas import (
    Execution,
    ExperimentOutcome,
    ExperimentResult,
    Fingerprint,
    Intervene,
    Observe,
    OutputExpectation,
    Prediction,
    Proposal,
    SetVariable,
    TargetExpectation,
    Timing,
)

TRACE = 'Traceback (most recent call last):\n  File "/work/repo/{}", line {}, in load\n    x\n{}\n'
ORIGINAL = TRACE.format("app.py", 3, "KeyError: 'color'")


def ran(exit_code: int | None, *, truncated: bool = False) -> Execution:
    return Execution(
        id="e", role="target", command="c", exit_code=exit_code, timed_out=exit_code is None,
        truncated=truncated, lines=1, seconds=1,
    )  # fmt: skip


def read(output: str, *, truncated: bool = False) -> Fingerprint:
    return fingerprint("e", output, 1, truncated=truncated)


def judge(output: str, *, expected: str = "", edited: tuple[str, ...] = (), truncated: bool = False) -> str:
    found = read(output, truncated=truncated)
    match = find_expected(expected, output, found) if expected else None
    return judge_target(ran(1), found, match, read(ORIGINAL), edited)[0]


def test_what_the_failing_command_did() -> None:
    assert judge_target(ran(0), None, None, read(ORIGINAL))[0] == "target_passes"
    assert judge_target(ran(None), None, None, read(ORIGINAL))[0] == "timed_out"
    assert judge(ORIGINAL) == "original_failure"
    assert judge(TRACE.format("app.py", 3, "KeyError: 'size'")) == "different_failure"
    assert judge("", truncated=True) == "insufficient_evidence"
    assert judge(ORIGINAL, truncated=True) == "insufficient_evidence"


def test_the_expected_error_next_to_something_new_is_not_progress() -> None:
    other = TRACE.format("other.py", 3, "KeyError: 'color'")
    assert judge(other) == "different_failure"
    assert judge(other, expected="KeyError: 'color'") == "insufficient_evidence"


def test_an_edit_that_only_moves_the_failing_line_changes_nothing() -> None:
    moved = ORIGINAL.replace("line 3", "line 5")
    assert judge(moved) == "insufficient_evidence"
    assert judge(moved, edited=("app.py",)) == "original_failure"
    assert judge(moved, edited=("other.py",)) == "insufficient_evidence"
    assert judge(moved.replace("color", "size"), edited=("app.py",)) == "different_failure"


@pytest.mark.parametrize(
    ("expected", "outcome", "prediction"),
    [
        ("passes", "target_passes", "met"),
        ("passes", "original_failure", "contradicted"),
        ("passes", "different_failure", "undecided"),
        ("original_failure", "original_failure", "met"),
        ("original_failure", "target_passes", "contradicted"),
        ("original_failure", "different_failure", "undecided"),
        ("different_failure", "different_failure", "met"),
        ("different_failure", "original_failure", "contradicted"),
        ("different_failure", "target_passes", "undecided"),
        *(
            (expected, outcome, "undecided")
            for expected in ("passes", "original_failure", "different_failure")
            for outcome in ("timed_out", "insufficient_evidence", "resource_limit", "invalid")
        ),
    ],
)
def test_predictions(expected: str, outcome: str, prediction: str) -> None:
    expectation = TargetExpectation.model_validate({"result": expected})
    assert check_prediction(expectation, cast(ExperimentOutcome, outcome), False)[0] == prediction


def test_a_predicted_error_must_be_there() -> None:
    expectation = TargetExpectation(result="different_failure", error="ast.Str")
    assert check_prediction(expectation, "different_failure", True)[0] == "met"
    assert check_prediction(expectation, "different_failure", False)[0] == "undecided"


@pytest.mark.parametrize(
    ("expectation", "exit_code", "output", "truncated", "outcome", "prediction"),
    [
        ({"contains": "yes"}, 0, "a yes b", False, "observed", "met"),
        # An error can repeat the command, and with it the expected text.
        ({"contains": "yes"}, 1, "a yes b", False, "insufficient_evidence", "undecided"),
        ({"contains": "yes"}, 1, "no", False, "insufficient_evidence", "undecided"),
        ({"lacks": "yes"}, 1, "no", False, "insufficient_evidence", "undecided"),
        ({"contains": "yes", "exit_code": 1}, 1, "a yes b", False, "observed", "met"),
        ({"contains": "yes", "exit_code": 0}, 1, "a yes b", False, "observed", "contradicted"),
        ({"contains": "yes"}, 0, "no", False, "observed", "contradicted"),
        ({"contains": "yes"}, 0, "no", True, "insufficient_evidence", "undecided"),
        ({"lacks": "yes"}, 0, "no", False, "observed", "met"),
        ({"lacks": "yes"}, 0, "no", True, "insufficient_evidence", "undecided"),
        ({"lacks": "yes"}, 0, "yes", True, "observed", "contradicted"),
        ({"lacks": "yes"}, 127, "", False, "insufficient_evidence", "undecided"),
        ({"exit_code": 127}, 127, "", False, "observed", "met"),
        ({"exit_code": 0}, None, "", False, "timed_out", "undecided"),
    ],
)
def test_observations(
    expectation: dict[str, object], exit_code: int | None, output: str, truncated: bool, outcome: str,
    prediction: str,
) -> None:  # fmt: skip
    wanted = OutputExpectation.model_validate(expectation)
    assert judge_output(wanted, ran(exit_code, truncated=truncated), output)[:2] == (outcome, prediction)


# --- Hypotheses ---


def done(
    number: int, outcome: str, prediction: str, action: Literal["intervene", "observe"] = "intervene",
    expected: str = "passes",
) -> tuple[Proposal, ExperimentResult]:  # fmt: skip
    now = datetime.now(UTC)
    if action == "observe":
        proposal = Proposal(
            hypothesis_id="H", action=Observe(command="x"), expectation=OutputExpectation(exit_code=0)
        )
    else:
        proposal = Proposal(
            hypothesis_id="H",
            action=Intervene(changes=(SetVariable(name="A", value="1"),)),
            expectation=TargetExpectation.model_validate({"result": expected}),
        )
    result = ExperimentResult(
        experiment_id=f"exp{number}", hypothesis_id="H", outcome=cast(ExperimentOutcome, outcome),
        prediction=cast(Prediction, prediction), reason="",
        timing=Timing(queued_at=now, finished_at=now, queue_seconds=0, run_seconds=0),
    )  # fmt: skip
    return proposal, result


REMOVED = done(1, "target_passes", "met")
AGAINST = done(2, "original_failure", "contradicted")
LOOKED = done(3, "observed", "met", "observe")
LOOKED_AGAINST = done(9, "observed", "contradicted", "observe")
OTHER = done(4, "different_failure", "undecided")
OTHER_AS_PREDICTED = done(5, "different_failure", "met", expected="different_failure")


@pytest.mark.parametrize(
    ("results", "status"),
    [
        ([], "proposed"),
        ([REMOVED], "intervention_validated"),
        ([AGAINST], "weakened"),
        ([LOOKED], "supported"),
        ([OTHER], "proposed"),
        ([OTHER_AS_PREDICTED], "supported"),
        ([LOOKED, AGAINST, OTHER], "weakened"),
        ([LOOKED_AGAINST], "weakened"),
        ([LOOKED, LOOKED_AGAINST], "supported"),
        ([REMOVED, LOOKED_AGAINST], "intervention_validated"),
        ([REMOVED, AGAINST, LOOKED], "intervention_validated"),
        *(([done(6, name, "undecided")], "proposed") for name in ("invalid", "timed_out", "not_applied")),
        # Even if a record were to claim it: these outcomes are never evidence.
        ([done(7, "invalid", "met"), done(8, "infrastructure_error", "contradicted")], "proposed"),
    ],
)
def test_the_status_of_a_hypothesis(results: list[tuple[Proposal, ExperimentResult]], status: str) -> None:
    for order in permutations(results):
        assert hypothesis_status(order)[0] == status


def test_nothing_here_calls_a_repair_verified() -> None:
    everything = [REMOVED, AGAINST, LOOKED, OTHER, OTHER_AS_PREDICTED]
    for size in range(len(everything) + 1):
        for some in permutations(everything, size):
            assert hypothesis_status(some)[0] not in ("repair_verified", "refuted")
    assert "Other changes might too" in hypothesis_status([REMOVED])[1]
    assert "exp2 came out against" in hypothesis_status([REMOVED, AGAINST])[1]
