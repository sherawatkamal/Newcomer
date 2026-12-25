"""Reading test results, and comparing them with and without a patch. Outputs were captured in the sandbox."""

from pathlib import Path

import pytest

from newcomer.investigate.schemas import Execution, SuiteCounts, SuiteRun, SuiteTest
from newcomer.investigate.suites import compare_suites, read_suite

OUTPUTS = Path(__file__).parent / "suite_outputs"


def execution(exit_code: int | None = 1) -> Execution:
    return Execution(
        id="x-target", role="target", command="npm test", exit_code=exit_code,
        timed_out=exit_code is None, truncated=False, lines=1, seconds=1,
    )  # fmt: skip


def read(output: str, junit: bytes | None = None) -> SuiteRun:
    return read_suite(execution(), output, junit)


@pytest.mark.parametrize("name", ["node_all.txt", "node_all_tap.txt"])
def test_node_names_every_test(name: str) -> None:
    suite = read((OUTPUTS / name).read_text())
    assert suite.level == "tests"
    found = {test.name: test.outcome for test in suite.tests}
    assert found["top"] == found["top #2"] == found["group > nested"] == "passed"
    assert found["bad"] == found["parent"] == "failed"
    assert found["skipped"] == found["later"] == "skipped"
    assert found["parent > child (1)"] == "passed"
    assert suite.counts.passed == 5 and suite.counts.skipped == 2
    files = [test for test in suite.tests if test.whole_file]
    assert [test.outcome for test in files] == (["could_not_run"] if "tap" in name else [])


def test_a_test_that_prints_like_the_runner_makes_the_names_unusable() -> None:
    suite = read((OUTPUTS / "node_all_noisy.txt").read_text())
    assert (suite.level, suite.counts.passed, suite.counts.failed) == ("counts", 5, 4)
    assert "test/a.test.js > bad" in {test.name for test in suite.tests}


JUNIT = b"""<?xml version="1.0" encoding="utf-8"?><testsuites><testsuite>
<testcase classname="" name="tests.test_b"><error message="collection failure">x</error></testcase>
<testcase classname="tests.test_a.TestX" name="test_m" />
<testcase classname="tests.test_a" name="test_p[&lt;c&gt;]" />
<testcase classname="tests.test_a" name="test_s"><skipped type="pytest.skip">r</skipped></testcase>
<testcase classname="tests.test_a" name="test_f"><failure message="assert 0">x</failure></testcase>
</testsuite></testsuites>"""
TOTALS = "===== 1 failed, 2 passed, 1 skipped, 3 warnings, 1 error in 0.02s ====="


def test_pytest_names_every_test_in_its_report() -> None:
    suite = read(TOTALS, JUNIT)
    assert suite.level == "tests"
    assert {test.name: test.outcome for test in suite.tests} == {
        "tests.test_a.TestX::test_m": "passed",
        "tests.test_a::test_p[<c>]": "passed",
        "tests.test_a::test_s": "skipped",
        "tests.test_a::test_f": "failed",
        "tests.test_b": "could_not_run",
    }
    assert [test.name for test in suite.tests if test.whole_file] == ["tests.test_b"]


@pytest.mark.parametrize(
    ("output", "junit"),
    [
        (TOTALS.replace("2 passed", "3 passed"), JUNIT),  # they disagree
        (f"{TOTALS}\n{TOTALS}", JUNIT),  # two runs, and the report of only the last
        (TOTALS, b"<testsuites><testcase"),
        (TOTALS, JUNIT.replace(b"?><", b"?><!DOCTYPE testsuites [<!ENTITY a 'b'>]><", 1)),
        (TOTALS, None),
    ],
)
def test_without_a_report_that_fits_only_the_totals_count(output: str, junit: bytes | None) -> None:
    assert read(output, junit).level == "counts"


def test_unittest_gives_totals_and_failing_names() -> None:
    suite = read((OUTPUTS.parent / "outputs" / "unittest.txt").read_text())
    assert suite.level == "counts" and suite.tests
    assert read(
        "Ran 5 tests in 0.1s\n\nFAILED (failures=1, errors=1, skipped=1, expected failures=1)"
    ).counts == (SuiteCounts(passed=1, failed=1, skipped=2, could_not_run=1))
    assert read("Ran 3 tests in 0.1s\n\nOK").counts == SuiteCounts(passed=3)


def test_other_programs_have_only_an_exit_code() -> None:
    assert read("3 files passed the check in 2 minutes").level == "exit_code"
    assert read_suite(execution(None), "", None).problem == "it took too long"


# --- Comparing ---


def suite(exit_code: int = 0, **tests: str) -> SuiteRun:
    counts = {kind: list(tests.values()).count(kind) for kind in set(tests.values())}
    return SuiteRun(
        command="npm test", execution_id="x", exit_code=exit_code, level="tests",
        counts=SuiteCounts.model_validate(counts),
        tests=tuple(
            SuiteTest.model_validate({"name": n, "outcome": o, "whole_file": n.startswith("file")})
            for n, o in tests.items()
        ),
    )  # fmt: skip


def plain(exit_code: int) -> SuiteRun:
    return SuiteRun(command="lint", execution_id="x", exit_code=exit_code, level="exit_code")


@pytest.mark.parametrize("now", ["failed", "skipped", "could_not_run", None])
def test_what_passed_must_still_pass(now: str | None) -> None:
    after = suite(a="passed", b=now) if now else suite(a="passed")
    found = compare_suites(suite(a="passed", b="passed"), after)
    assert found.result == "regressed"
    assert found.regressions == (f"b: passed before, now {(now or 'missing').replace('_', ' ')}",)


def test_what_failed_may_go_on_failing() -> None:
    before = suite(1, a="passed", b="failed", c="failed", d="skipped")
    found = compare_suites(before, suite(1, a="passed", b="failed", c="passed", d="skipped"))
    assert (found.result, found.still_failing, found.now_passing) == ("kept", ("b",), ("c",))


def test_failing_tests_that_are_new_or_were_skipped_are_regressions() -> None:
    before = suite(1, a="passed", b="failed", c="skipped")
    assert compare_suites(before, suite(1, a="passed", b="failed", c="failed")).result == "regressed"
    more = suite(1, a="passed", b="failed", c="skipped", d="failed")
    assert compare_suites(before, more).regressions == ("d: is new and fails",)


def test_tests_that_a_broken_file_had_hidden_are_no_regression() -> None:
    before = suite(1, a="passed", file="could_not_run")
    found = compare_suites(before, suite(1, a="passed", b="failed", c="passed"))
    assert found.result == "kept" and "could not be loaded before: b" in found.limits[0]


def test_a_failing_test_that_is_gone_is_not_repaired() -> None:
    assert compare_suites(suite(1, a="passed", b="failed"), suite(a="passed")).result == "unclear"


def test_nothing_that_passed_gives_nothing_to_compare() -> None:
    assert compare_suites(suite(1, a="failed"), suite(a="passed")).result == "nothing_to_keep"
    assert compare_suites(plain(1), plain(0)).result == "nothing_to_keep"


def test_exit_codes_alone() -> None:
    assert compare_suites(plain(0), plain(0)).result == "kept"
    assert compare_suites(plain(0), plain(1)).result == "regressed"
    # Such as a limit on coverage: every test passes, and the command fails.
    assert compare_suites(suite(a="passed"), suite(1, a="passed")).result == "regressed"


def test_losing_the_names_is_unclear() -> None:
    lost = suite(a="passed").model_copy(update={"level": "counts", "tests": ()})
    assert compare_suites(suite(a="passed"), lost).result == "unclear"
    assert compare_suites(suite(a="passed"), plain(0)).result == "unclear"


def test_totals_find_one_repaired_and_another_broken() -> None:
    def totals(passed: int, *failing: str) -> SuiteRun:
        tests = tuple(SuiteTest(name=name, outcome="failed") for name in failing)
        counts = SuiteCounts(passed=passed, failed=len(failing))
        return SuiteRun(
            command="x", execution_id="x", exit_code=1, level="counts", counts=counts, tests=tests
        )

    assert compare_suites(totals(5, "a"), totals(5, "b")).result == "regressed"
    assert compare_suites(totals(5, "a"), totals(4, "a")).result == "regressed"
    assert compare_suites(totals(5, "a"), totals(5, "a")).result == "kept"
