"""When a repair counts as verified."""

import pytest

from newcomer.investigate.fingerprint import fingerprint
from newcomer.investigate.schemas import (
    Check,
    Environment,
    Execution,
    RegressionBaseline,
    ReproductionSpec,
    SuiteComparison,
    SuiteRun,
)
from newcomer.investigate.suites import compare_suites, read_suite
from newcomer.investigate.verdict import (
    check_acceptance,
    check_regression,
    check_setup,
    check_target,
    compare_environments,
    decide,
)

CRASH = (
    'Traceback (most recent call last):\n  File "/work/repo/app.py", line 3, in <module>\nValueError: no rate'
)
HERE = Environment(base_image_id="sha256:1", system="Debian", runtimes={"python": "3.14"})


def execution(exit_code: int | None, command: str = "python app.py") -> Execution:
    return Execution(
        id="x", role="target", command=command, exit_code=exit_code, timed_out=exit_code is None,
        truncated=False, lines=1, seconds=1,
    )  # fmt: skip


def target(before: str, after: str, exit_code: int | None, expected: str = "") -> Check:
    contract = ReproductionSpec(setup=(), command="python app.py", expected_error=expected, timeout_seconds=5)
    one, two = execution(1), execution(exit_code)
    original = fingerprint("x", before, 1, truncated=False)
    return check_target(
        contract,
        read_suite(one, before, None),
        original,
        two,
        after,
        read_suite(two, after, None),
        {"app.py"},
    )


def test_a_program_that_works_now() -> None:
    assert target(CRASH, "1 EUR = 1.1 USD", 0).result == "passed"


@pytest.mark.parametrize(
    ("after", "exit_code", "result", "reason"),
    [
        (CRASH, 1, "failed", "original failure is still there"),
        (CRASH.replace("no rate", "no file"), 1, "failed", "another way"),
        (f"warning\n{CRASH}", 0, "unclear", "still contains"),
        ("", None, "unclear", "did not finish"),
        ("something else", 1, "failed", "fails"),
    ],
)
def test_a_program_that_does_not(after: str, exit_code: int | None, result: str, reason: str) -> None:
    check = target(CRASH, after, exit_code)
    assert check.result == result and reason in check.detail


def test_the_expected_error_must_be_gone() -> None:
    assert target(CRASH, "note: rate missing", 0, expected="rate missing").result == "unclear"


def node(*lines: str, passed: int, failed: int, suites: int = 0, skipped: int = 0) -> str:
    totals = {
        "tests": passed + failed + skipped, "suites": suites, "pass": passed, "fail": failed,
        "cancelled": 0, "skipped": skipped, "todo": 0,
    }  # fmt: skip
    return "\n".join([*lines, *(f"ℹ {name} {count}" for name, count in totals.items())])  # noqa: RUF001


SKIPPED = node(
    "▶ money", "  ✔ a (1ms)", "  ﹣ b (1ms) # SKIP", "✔ money (2ms)", passed=1, failed=0, suites=1, skipped=1
)  # fmt: skip
BROKEN = node("▶ money", "  ✔ a (1ms)", "  ✖ b (1ms)", "✖ money (2ms)", passed=1, failed=1, suites=1)


def test_a_failing_test_in_a_suite_is_repaired() -> None:
    """The suite and the test both fail, but only one more test passes afterwards."""
    after = node("▶ money", "  ✔ a (1ms)", "  ✔ b (1ms)", "✔ money (2ms)", passed=2, failed=0, suites=1)
    assert target(BROKEN, after, 0).result == "passed"


@pytest.mark.parametrize(
    ("after", "exit_code", "reason"),
    [
        (node("✔ a (1ms)", "✔ c (1ms)", passed=2, failed=0), 0, "no longer exists"),
        (SKIPPED, 0, "is skipped now"),
        (node(passed=0, failed=0), 0, "no test passed"),
        (BROKEN, 0, "1 of its tests fail"),
    ],
)  # fmt: skip
def test_the_failing_test_itself_must_pass(after: str, exit_code: int, reason: str) -> None:
    check = target(BROKEN, after, exit_code)
    assert check.result == "failed" and reason in check.detail


def test_without_names_the_total_shows_that_a_test_is_gone() -> None:
    before = "Ran 7 tests in 0.1s\n\nFAILED (failures=2)"
    assert target(before, "Ran 7 tests in 0.1s\n\nOK", 0).result == "passed"
    assert target(before, "Ran 6 tests in 0.1s\n\nOK", 0).result == "unclear"
    assert target(before, "all fine", 0).result == "unclear"


# --- Setup and environment ---


@pytest.mark.parametrize(
    ("edited", "output", "result"),
    [
        ("requirements.txt", "No matching distribution found for six==99", "failed"),
        ("requirements.txt", "Temporary failure in name resolution", "unclear"),
        ("app.py", "No matching distribution found for six==99", "unclear"),
    ],
)
def test_a_setup_that_fails_with_the_patch(edited: str, output: str, result: str) -> None:
    assert check_setup(execution(1, "pip install"), output, {edited}, "").result == result


def packages(**python: str) -> Environment:
    return HERE.model_copy(update={"packages": {"python": python}})


def test_only_a_patched_list_of_dependencies_explains_other_versions() -> None:
    old, new = packages(six="1.0", own="0.1+g123"), packages(six="1.1", own="0.1+g456")
    check, differences, _ = compare_environments(old, new, {"sub/requirements-dev.txt"}, True)
    assert check.result == "passed" and differences == ("six: 1.0 -> 1.1",)
    assert compare_environments(old, new, {"app.py"}, True)[0].result == "unclear"
    assert compare_environments(old, old, {"app.py"}, True)[0].result == "passed"
    assert compare_environments(old, old, {"app.py"}, False)[0].result == "unclear"
    _, _, limits = compare_environments(packages(pytest="8.0"), packages(pytest="9.0"), {"setup.cfg"}, True)
    assert "runs or supports the tests" in limits[0]


# --- The verdict ---


def check(name: str, result: str) -> Check:
    return Check.model_validate({"name": name, "result": result, "detail": f"{name} {result}"})


def suite(level: str = "tests", problem: str = "") -> SuiteRun:
    return SuiteRun.model_validate(
        {"command": "npm test", "execution_id": "x", "exit_code": 0, "level": level, "problem": problem}
    )


def baseline(problem: str = "") -> RegressionBaseline:
    found = fingerprint("x", CRASH, 1, truncated=False)
    one = suite(problem=problem)
    return RegressionBaseline(target=one, regression=(one,), fingerprint=found, environment=HERE)


RESULTS = {"passed": "kept", "failed": "regressed", "unclear": "unclear", "unavailable": "nothing_to_keep"}


def compared(result: str) -> SuiteComparison:
    return SuiteComparison.model_validate(
        {"command": "npm test", "before": suite(), "after": suite(), "result": result, "reason": "Because."}
    )


@pytest.mark.parametrize(
    ("checks", "verdict"),
    [
        ([("target", "passed"), ("regression", "passed")], "verified"),
        ([("target", "passed"), ("regression", "passed"), ("regression", "unavailable")], "verified"),
        ([("target", "passed"), ("regression", "unavailable")], "target_resolved"),
        ([("target", "passed")], "target_resolved"),
        ([("target", "passed"), ("regression", "unclear")], "inconclusive"),
        ([("target", "unclear"), ("regression", "failed")], "rejected"),
        ([("target", "passed"), ("regression", "passed"), ("policy", "failed")], "rejected"),
        ([("environment", "unclear"), ("target", "failed")], "inconclusive"),
        ([("environment", "unclear"), ("target", "passed"), ("regression", "passed")], "inconclusive"),
        ([("regression", "passed")], "inconclusive"),
        ([], "inconclusive"),
    ],
)
def test_the_verdict(checks: list[tuple[str, str]], verdict: str) -> None:
    suites = [compared(RESULTS[result]) for name, result in checks if name == "regression"]
    assert decide([check(*one) for one in checks], baseline(), suites)[0] == verdict


def test_a_regression_command_that_could_not_be_used_prevents_full_verification() -> None:
    checks = [check("target", "passed"), check("regression", "passed")]
    assert decide(checks, baseline("it took too long"), [compared("kept")])[0] == "target_resolved"


def test_one_complete_comparison_does_not_make_up_for_another() -> None:
    checks = [check("target", "passed"), check("regression", "passed"), check("regression", "unavailable")]
    verdict, reason = decide(checks, baseline(), [compared("kept"), compared("unproven")])
    assert verdict == "target_resolved" and "only in part. npm test: Because." in reason


def test_a_regression_outweighs_missing_names() -> None:
    checks = [check("target", "passed"), check("regression", "unavailable"), check("regression", "failed")]
    assert decide(checks, baseline(), [compared("unproven"), compared("regressed")])[0] == "rejected"


@pytest.mark.parametrize(
    ("output", "after", "verdict"),
    [
        ("Ran 7 tests in 0.1s\n\nOK", 0, "target_resolved"),
        ("all fine", 0, "target_resolved"),
        ("all fine", 1, "rejected"),
        ("✔ a (1ms)", 0, "verified"),
    ],
)
def test_from_the_output_to_the_verdict(output: str, after: int, verdict: str) -> None:
    if "✔" in output:
        output = node(output, passed=1, failed=0)
    pair = compare_suites(one_run(0, output), one_run(after, output))
    checks = [check("target", "passed"), check_regression(pair)]
    assert decide(checks, baseline(), [pair])[0] == verdict


def one_run(exit_code: int | None, output: str = "", problem: str = "") -> SuiteRun:
    return read_suite(execution(exit_code, "check"), output, None, problem)


@pytest.mark.parametrize(
    ("before", "after", "result"),
    [
        (one_run(1), one_run(0), "passed"),
        (one_run(0), one_run(0), "passed"),
        (one_run(1), one_run(1), "failed"),  # that it failed before is no excuse
        (one_run(0), one_run(1), "failed"),
        (one_run(1), one_run(127), "unclear"),
        (one_run(1), one_run(None, problem="it took too long"), "unclear"),
        (one_run(1), one_run(0, node(passed=0, failed=0)), "unclear"),
        (one_run(1), one_run(0, node(passed=1, failed=1)), "failed"),
    ],
)
def test_a_check_of_the_behavior_must_pass(before: SuiteRun, after: SuiteRun, result: str) -> None:
    check = check_acceptance(before, after)
    assert (check.name, check.result) == ("acceptance", result)


def test_checks_of_the_behavior_are_no_regression_tests() -> None:
    passed = [("target", "passed"), ("acceptance", "passed")]
    verdict, reason = decide([check(*one) for one in passed], baseline())
    assert verdict == "target_resolved"
    assert "your check of the behavior passed" in reason
    assert decide([check(*passed[0]), check("acceptance", "failed")], baseline())[0] == "rejected"
