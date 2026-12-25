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


MOCHA = {
    "at the root": "passed",
    "Stock > counts": "passed",
    "Stock > is slow": "passed",
    "Stock > fails: with a colon": "failed",
    "Stock > is not written yet": "skipped",
    "Stock > skips itself": "skipped",
    "Stock > has a twin": "passed",
    "Stock > has a twin #2": "passed",
    "Stock > prints": "passed",
    "Stock > deeper > counts": "passed",
    "Stock > deeper > fails too": "failed",
    "Stock > last > needs 2) things": "passed",
    'Hooks > before each > "before each" hook for "never runs"': "could_not_run",
    "Hooks > after > works": "passed",
}


@pytest.mark.parametrize("version", ["5", "11"])
def test_mocha_names_every_test(version: str) -> None:
    suite = read((OUTPUTS / f"mocha{version}_all.txt").read_text())
    assert (suite.level, suite.names_missing) == ("tests", "")
    assert {test.name: test.outcome for test in suite.tests} == MOCHA
    assert (suite.counts.passed, suite.counts.skipped, suite.counts.failed) == (9, 2, 3)
    assert [test.name for test in suite.tests if test.whole_file] == list(MOCHA)[-2:-1], "a hook hides tests"


def test_mocha_of_real_projects() -> None:
    """From the evaluation of stage 5.1. Both have tests that fail without any patch too."""
    upload = read((OUTPUTS / "mocha_graphql_upload.txt").read_text())
    extract = read((OUTPUTS / "mocha_node_extract.txt").read_text())
    assert (upload.level, upload.counts.passed, upload.counts.failed) == ("tests", 53, 5)
    assert (extract.level, extract.counts.passed, extract.counts.failed) == ("tests", 9, 1)
    assert len({test.name for test in upload.tests}) == 58
    assert compare_suites(upload, upload).result == "kept"


@pytest.mark.parametrize("name", ["fake_mark", "fake_suite", "dot"])
def test_mocha_without_certain_names_is_no_evidence(name: str) -> None:
    """A test that prints like the reporter, and a reporter that names no tests."""
    suite = read_suite(execution(0), (OUTPUTS / f"mocha11_{name}.txt").read_text(), None)
    assert suite.level == "counts" and "doesn't name each test" in suite.names_missing
    compared = compare_suites(suite, suite)
    assert compared.result == "unproven" and "can't be compared one by one" in compared.reason
    fewer = suite.model_copy(update={"counts": SuiteCounts(passed=suite.counts.passed - 1)})
    assert compare_suites(suite, fewer).result == "regressed", "what is known still counts"


def test_mocha_output_with_parts_missing() -> None:
    whole = (OUTPUTS / "mocha11_all.txt").read_text()
    cut = read_suite(execution().model_copy(update={"truncated": True}), whole, None)
    assert cut.level == "counts" and "part of its output is missing" in cut.names_missing
    lines = whole.split("\n")
    for gone in range(len(lines)):
        rest = "\n".join(lines[:gone] + lines[gone + 1 :])
        suite = read(rest)
        # Without its title, a suite looks like the one before it. Only a cut output lacks one, and then
        # no names are used at all. Everything else that is gone is noticed.
        if suite.level == "tests" and lines[gone].strip() not in ("Stock", "deeper", "last", "after"):
            assert {t.name for t in suite.tests} == set(MOCHA), f"without {lines[gone]!r}"
    no_totals = read(whole[: whole.index("  9 passing")])
    assert no_totals.level == "exit_code" and "no totals" in no_totals.names_missing
    crashed = read((OUTPUTS / "mocha11_load.txt").read_text())
    assert (crashed.level, crashed.names_missing) == ("exit_code", "")


def test_a_mocha_test_that_breaks_is_a_regression() -> None:
    before = (OUTPUTS / "mocha11_clean.txt").read_text()
    after = before.replace("    ✔ b\n", "    1) b\n").replace("3 passing", "2 passing")
    after = after.replace("  1 pending\n", "  1 pending\n  1 failing\n\n  1) One\n       b:\n     Error: x\n")
    compared = compare_suites(read_suite(execution(0), before, None), read(after))
    assert compared.result == "regressed" and compared.regressions[0].startswith("One > b: passed before")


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


def test_exit_codes_alone_show_a_regression_but_not_that_there_is_none() -> None:
    same = compare_suites(plain(0), plain(0))
    assert same.result == "unproven" and "can't be compared one by one" in same.reason
    assert compare_suites(plain(0), plain(1)).result == "regressed"
    # Some of its tests may have passed before. Nobody knows.
    assert compare_suites(plain(1), plain(0)).result == "unproven"
    assert compare_suites(plain(1), plain(1)).result == "unproven"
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
    same = compare_suites(totals(5, "a"), totals(6))
    assert same.result == "unproven" and "Before, 5 tests passed, and now 6" in same.reason
    assert compare_suites(totals(0, "a"), totals(1)).result == "nothing_to_keep"
    named = suite(1, a="failed", b="passed")
    assert compare_suites(totals(1, "a"), named).result == "unproven", "names are needed on both sides"


@pytest.mark.parametrize(
    ("runner", "output"),
    [
        ("unittest", "Ran 7 tests in 0.1s\n\nOK"),
        ("pytest", "7 passed in 0.10s"),  # its list of tests is missing
        ("node", "ℹ tests 7\nℹ suites 0\nℹ pass 7\nℹ fail 0\nℹ cancelled 0\nℹ skipped 0\nℹ todo 0"),  # noqa: RUF001
        ("mocha", "\n  7 passing (5ms)\n"),
        ("another", "Tests: 7 passed, 7 total"),
    ],
)
def test_every_runner_needs_names(runner: str, output: str) -> None:
    run = read_suite(execution(0), output, None)
    assert run.level != "tests" and compare_suites(run, run).result == "unproven"


def test_tests_that_share_a_name_may_have_changed_places() -> None:
    def twins(first: str, second: str) -> SuiteRun:
        one = suite(a=first, b=second, c="passed")
        tests = [t.model_copy(update={"name": n}) for t, n in zip(one.tests, ("a", "a #2", "c"), strict=True)]
        return one.model_copy(update={"tests": tuple(tests), "exit_code": int("failed" in (first, second))})

    before = twins("passed", "failed")
    assert compare_suites(before, before).result == "unproven", "either of the two may fail now"
    assert compare_suites(before, twins("passed", "passed")).result == "kept"
    alike = twins("passed", "passed")
    assert compare_suites(alike, alike).result == "kept"
