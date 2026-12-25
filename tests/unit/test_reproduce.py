"""The contract, and the rules that turn two runs into a result."""

import pytest
from pydantic import ValidationError

from newcomer.errors import UserError
from newcomer.investigate.fingerprint import compare, find_expected, fingerprint
from newcomer.investigate.reproduce import Request, conclude, freeze_contract
from newcomer.investigate.schemas import Conclusion, RepoProfile, ReproductionSpec, Run, RunStatus

ERROR = 'Traceback (most recent call last):\n  File "/work/repo/a.py", line 1, in f\n    x\nKeyError: {}\n'


def contract(**changes: object) -> ReproductionSpec:
    return ReproductionSpec.model_validate({"setup": (), "command": "run", "timeout_seconds": 60, **changes})


def failed(output: str, expected: str = "", *, truncated: bool = False) -> Run:
    found = fingerprint("x", output, 1, truncated=truncated)
    match = find_expected(expected, output, found) if expected else None
    return Run(number=1, status="failed", fingerprint=found, expected=match)


def ended(status: RunStatus, detail: str = "") -> Run:
    return Run(number=1, status=status, detail=detail)


def judge(first: Run, second: Run, expected: str = "") -> Conclusion:
    both = first.fingerprint and second.fingerprint and compare(first.fingerprint, second.fingerprint)
    return conclude(contract(expected_error=expected), [first, second], both or None)


@pytest.mark.parametrize(
    ("first", "second", "outcome"),
    [
        ("passed", "passed", "not_reproduced"),
        ("setup_failed", "setup_failed", "setup_failed"),
        ("setup_failed", "passed", "setup_failed"),
        ("setup_timed_out", "setup_failed", "setup_failed"),
        ("timed_out", "timed_out", "timed_out"),
        ("timed_out", "passed", "timed_out"),
        ("unavailable", "unavailable", "blocked"),
        ("resource_limit", "passed", "inconclusive"),
        ("container_error", "passed", "error"),
        ("container_error", "setup_failed", "error"),
    ],
)
def test_runs_that_did_not_both_fail(first: RunStatus, second: RunStatus, outcome: str) -> None:
    assert judge(ended(first, "x"), ended(second, "x")).outcome == outcome


def test_the_same_failure_twice_is_reproduced() -> None:
    one = failed(ERROR.format("'a'"))
    found = judge(one, one)
    assert found.outcome == "reproduced"
    assert "nobody has confirmed" in found.limits[0]
    expected = failed(ERROR.format("'a'"), "KeyError: 'a'")
    assert judge(expected, expected, "KeyError: 'a'") == Conclusion(
        outcome="reproduced", reason="The command failed in the same way in 2 of 2 new containers."
    )


def test_two_different_failures_are_unstable_and_not_called_flaky() -> None:
    found = judge(failed(ERROR.format("'a'")), failed(ERROR.format("'b'")))
    assert found.outcome == "unstable"
    once = judge(failed(ERROR.format("'a'")), ended("passed"))
    assert (once.outcome, once.reason) == ("unstable", "The command failed in 1 of 2 runs.")
    for conclusion in (found, once):
        assert "flaky" not in conclusion.model_dump_json().lower()


def test_an_uncertain_comparison_needs_the_expected_error() -> None:
    one, two = "Error at step 1\n", "Error at step 2\n"
    assert judge(failed(one), failed(two)).outcome == "inconclusive"
    found = judge(failed(one, "Error at step"), failed(two, "Error at step"), "Error at step")
    assert found.outcome == "reproduced"
    assert any("can't tell if both runs failed in exactly the same way" in limit for limit in found.limits)


def test_a_failure_without_the_expected_error_is_another_failure() -> None:
    other = failed(ERROR.format("'a'"), "ValueError")
    assert judge(other, other, "ValueError").outcome == "different_failure"
    right = failed("ValueError\n", "ValueError")
    assert judge(right, other, "ValueError").outcome == "unstable"
    cut = failed(ERROR.format("'a'"), "ValueError", truncated=True)
    assert judge(cut, cut, "ValueError").outcome == "inconclusive"


def test_expected_text_outside_the_error_is_pointed_out() -> None:
    logged = failed("warning: low disk\n" + ERROR.format("'a'"), "low disk")
    found = judge(logged, logged, "low disk")
    assert found.outcome == "reproduced"
    assert "not in the error that we recognized" in found.limits[0]


def test_the_contract_cannot_be_changed() -> None:
    spec = contract(setup=("a", "b"))
    with pytest.raises(ValidationError, match="frozen"):
        spec.command = "true"
    with pytest.raises(AttributeError):
        spec.setup.append("c")  # type: ignore[attr-defined]
    assert spec.sha256 == contract(setup=("a", "b")).sha256
    changed = [
        contract(setup=("a b",)),
        contract(command="x"),
        contract(expected_error="x"),
        contract(folder="x"),
    ]
    assert len({spec.sha256, *(other.sha256 for other in changed)}) == 5


@pytest.mark.parametrize(
    "changes",
    [{"command": " "}, {"setup": ("",)}, {"folder": "../x"}, {"folder": "/etc"}, {"folder": "a/../../b"},
     {"timeout_seconds": 0}, {"unknown": 1}],
)  # fmt: skip
def test_an_unusable_contract_is_refused(changes: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        contract(**changes)


def test_what_the_user_gives_comes_before_what_we_find() -> None:
    profile = RepoProfile(
        folder=".", languages=(), findings=(), setup=("npm ci",), regression=("npm test", "x")
    )
    spec, given = freeze_contract(Request("x"), profile)
    assert (spec.setup, spec.regression, given) == (("npm ci",), ("npm test",), ("command",))
    request = Request("x", setup=(), expected_error="e", regression=("y",))
    spec, given = freeze_contract(request, profile)
    assert (spec.setup, spec.regression) == ((), ("y",))
    assert given == ("command", "setup", "expected_error", "regression")
    unknown = profile.model_copy(update={"setup": None, "setup_note": "This node project uses yarn."})
    with pytest.raises(UserError, match=r"uses yarn[\s\S]*--setup"):
        freeze_contract(Request("x"), unknown)
    assert freeze_contract(request, unknown)[0].setup == ()
