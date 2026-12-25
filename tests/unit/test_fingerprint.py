"""Uses real output, captured in the sandbox (tests/unit/outputs)."""

from pathlib import Path

import pytest

from newcomer.investigate.fingerprint import compare, find_expected, fingerprint, normalize
from newcomer.investigate.schemas import Fingerprint

OUTPUTS = Path(__file__).parent / "outputs"


def real(name: str) -> str:
    return (OUTPUTS / f"{name}.txt").read_text()


def read(output: str, exit_code: int | None = 1, *, truncated: bool = False) -> Fingerprint:
    return fingerprint("run1-target", output, exit_code, truncated=truncated)


def result(first: str, second: str) -> str:
    return compare(read(first), read(second)).result


# --- Reading ---


@pytest.mark.parametrize(
    ("name", "kind", "error_type", "message", "place"),
    [
        ("python_syntax", "python_error", "SyntaxError", "'(' was never closed", "syn.py:2"),
        ("python_chain", "python_error", "ValueError", "bad\nsecond line", "chain.py:4"),
        ("node_syntax", "node_error", "SyntaxError", "Unexpected token ';'", "syn.js:1"),
        ("node_error", "node_error", "Error", "port 3000 in use", "rej.js:1"),
        (
            "node_missing",
            "node_error",
            "Error",
            "Cannot find module 'nothere'\nRequire stack:\n- /work/repo/miss.js",
            "miss.js:1",
        ),
        (
            "node_exports",
            "node_error",
            "Error [ERR_PACKAGE_PATH_NOT_EXPORTED]",
            "Package subpath './lib/sync' is not defined by \"exports\""
            " in /work/repo/node_modules/csv-parse/package.json",
            None,
        ),
    ],
)
def test_reads_the_error_that_ended_a_program(
    name: str, kind: str, error_type: str, message: str, place: str | None
) -> None:
    found = read(real(name))
    (failure,) = found.failures
    assert (found.kind, failure.test, failure.error_type, failure.message) == (kind, "", error_type, message)
    assert (failure.location and f"{failure.location.path}:{failure.location.line}") == place


def test_reads_every_failing_pytest_test_with_its_own_error() -> None:
    found = read(real("pytest"))
    assert found.kind == "pytest"
    read_failures = [
        (f.test, f.error_type, f.message.split("\n")[0], f.location and f.location.line)
        for f in found.failures
    ]
    assert read_failures == [
        ("test_a.py::TestBill::test_total", "AssertionError", "assert 4 == 3", 5),
        ("test_a.py::test_db", "ConnectionError", "port 5432 refused", 9),
        ("test_a.py::test_deep", "KeyError", "'key'", 12),
        ("test_a.py::test_param[a b]", "AssertionError", "assert 'a b' == 'x'", 7),
        ("test_a.py::test_param[c - d]", "AssertionError", "assert 'c - d' == 'x'", 7),
    ]  # fmt: skip
    (quiet,) = read(real("pytest_quiet")).failures
    assert (quiet.test, quiet.error_type) == ("test_a.py::test_deep", "KeyError")


def test_reads_why_pytest_could_not_load_a_file() -> None:
    (failure,) = read(real("pytest_collecting"), 2).failures
    assert (failure.test, failure.error_type) == ("tests/test_guests.py", "ImportError")
    assert failure.message.startswith("cannot import name 'url_quote' from 'werkzeug.urls'")
    assert failure.location and (failure.location.path, failure.location.line) == ("guestlist.py", 1)


def test_reads_unittest_and_its_subtests() -> None:
    found = read(real("unittest"))
    assert found.kind == "unittest"
    assert [(f.test, f.error_type, f.message) for f in found.failures] == [
        ("test_a (ut.T.test_a)", "AssertionError", "3 != 4"),
        ("test_b (ut.T.test_b)", "KeyError", "'x'"),
        ("test_c (ut.T.test_c) (i=0)", "AssertionError", "False is not true"),
        ("test_c (ut.T.test_c) (i=1)", "AssertionError", "False is not true"),
    ]


def test_reads_the_same_from_both_formats_of_node_test() -> None:
    spec, tap = read(real("node_spec")), read(real("node_tap"))
    assert spec.kind == tap.kind == "node_test"
    expected = [
        ("a.test.js > adds", "3 !== 4", "a.test.js:2"),
        ("a.test.js > deep", "b: [", "a.test.js:4"),
        ("a.test.js > throws", "nope", "a.test.js:3"),
    ]
    for found in (spec, tap):
        assert [f.test for f in found.failures] == [test for test, _, _ in expected]
        for failure, (_, text, place) in zip(found.failures, expected, strict=True):
            assert text in failure.message
            assert failure.location and f"{failure.location.path}:{failure.location.line}" == place


def test_reads_npm_and_missing_programs() -> None:
    (script,) = read(real("npm_missing_script")).failures
    assert script.message.startswith('Missing script: "nope"')
    assert "_logs" not in script.message
    (conflict,) = read(real("npm_eresolve")).failures
    assert conflict.error_type == "npm ERESOLVE"
    assert 'peer react@"17.0.0" from react-dom@17.0.0' in conflict.message
    missing = read(real("not_found"), 127)
    assert (missing.kind, missing.failures[0].message) == ("command_not_found", "nosuch")


@pytest.mark.parametrize("name", [path.stem for path in sorted(OUTPUTS.iterdir())])
def test_evidence_points_at_the_real_lines(name: str) -> None:
    output = real(name)
    lines = output.split("\n")
    found = read(output)
    assert found.failures
    for failure in found.failures:
        evidence = failure.evidence
        assert 1 <= evidence.first_line <= evidence.last_line <= len(lines)
        copied = lines[evidence.first_line - 1 : evidence.last_line][:20]
        assert evidence.text.split("\n")[: len(copied)] == copied
        first = failure.raw_message.split("\n")[0]
        assert first in "\n".join(lines[evidence.first_line - 1 : evidence.last_line])


# --- Normalizing ---


@pytest.mark.parametrize(
    ("text", "normalized"),
    [
        ("<Bill object at 0xffffb2419a90>", "<Bill object at <address>>"),
        ("open /tmp/tmpa1b2c3d4/x.db", "open /tmp/<random>/x.db"),
        ("/tmp/pytest-of-root/pytest-12/data", "/tmp/<random>/data"),
        ("2026-12-24T19:26:43.123Z started", "<time> started"),
        ("(node:4711) Warning", "(node:<pid>) Warning"),
    ],
)
def test_replaces_what_changes_from_run_to_run(text: str, normalized: str) -> None:
    assert normalize(text) == normalized


@pytest.mark.parametrize(
    "text",
    [
        "expected 3, got 4",
        "connect ECONNREFUSED 127.0.0.1:5432",
        "flask==2.0.3 requires werkzeug>=2.0",
        "HTTP 404 instead of 200",
        "timeout of 2000ms exceeded",
        "line 12 of /tmp/config-a.json",
        "flags are 0xdeadbeef",
        "released on 2024-05-04",
        "No module named 'python3'",
    ],
)
def test_keeps_what_tells_failures_apart(text: str) -> None:
    assert normalize(text) == text


# --- Comparing ---


@pytest.mark.parametrize("name", [path.stem for path in sorted(OUTPUTS.iterdir())])
def test_a_failure_is_the_same_as_itself(name: str) -> None:
    assert result(real(name), real(name)) == "same"


def test_noise_does_not_make_a_difference() -> None:
    first = real("pytest")
    second = first.replace("0xffffb2419a90", "0xaaaabbbbcccc").replace("in 0.02s", "in 0.31s")
    assert first != second
    assert result(first, second) == "same"
    npm = real("npm_missing_script")
    assert result(npm, npm.replace("2026-12-25T00_19_11_299Z", "2026-12-25T00_20_59_001Z")) == "same"
    node = real("node_spec")
    assert result(node, node.replace("0.84525ms", "1.2ms")) == "same"


def trace(error: str, line: int = 3, function: str = "load", file: str = "app.py") -> str:
    frame = f'  File "/work/repo/{file}", line {line}, in {function}\n    x()\n'
    return f"Traceback (most recent call last):\n{frame}{error}\n"


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("ModuleNotFoundError: No module named 'yaml'", "ModuleNotFoundError: No module named 'toml'"),
        ("AssertionError: expected 3, got 4", "AssertionError: expected 3, got 5"),
        ("ConnectionError: port 5432 refused", "ConnectionError: port 6379 refused"),
        ("ImportError: needs numpy 1.26.4", "ImportError: needs numpy 2.0.0"),
        ("KeyError: 'name'", "ValueError: 'name'"),
        ("RuntimeError: HTTP 404", "RuntimeError: HTTP 500"),
        ("RuntimeError: exit status 1", "RuntimeError: exit status 2"),
        ("OSError: flags 0xdeadbeef", "OSError: flags 0xcafebabe"),
    ],
)
def test_failures_that_mean_something_else_are_never_the_same(first: str, second: str) -> None:
    assert result(trace(first), trace(second)) == "different"


def test_the_same_error_in_another_place_is_different() -> None:
    error = "KeyError: 'name'"
    assert result(trace(error), trace(error, function="save")) == "different"
    assert result(trace(error), trace(error, file="other.py")) == "different"
    assert result(trace(error), trace(error, line=9)) == "uncertain"


def test_another_set_of_failing_tests_is_different() -> None:
    full = real("pytest")
    fewer = full.replace("FAILED test_a.py::test_deep - KeyError: 'key'\n", "")
    comparison = compare(read(full), read(fewer))
    assert (comparison.result, comparison.differences[0].what) == ("different", "set of failing tests")
    assert comparison.differences[0].first == "test_a.py::test_deep"
    # Only one compared value changed.
    assert result(full, full.replace("assert 4 == 3", "assert 5 == 3")) == "different"
    spec = real("node_spec")
    assert result(spec, spec.replace("3 !== 4", "3 !== 5")) == "different"


def test_tests_with_the_same_name_in_two_files_are_kept_apart() -> None:
    def output(first: str, second: str) -> str:
        sections = "".join(
            f"____ test_total ____\n\n>   check()\nE   ValueError: {text}\n\n{file}:3: ValueError\n"
            for file, text in (("test_a.py", first), ("test_b.py", second))
        )
        lines = "FAILED test_a.py::test_total - V...\nFAILED test_b.py::test_total - V...\n"
        return (
            f"=== FAILURES ===\n{sections}=== short test summary info ===\n{lines}=== 2 failed in 0.1s ===\n"
        )

    found = read(output("one", "two"))
    assert [(f.test, f.message) for f in found.failures] == [
        ("test_a.py::test_total", "one"),
        ("test_b.py::test_total", "two"),
    ]
    assert result(output("one", "two"), output("other", "two")) == "different"


def test_another_exit_code_is_different() -> None:
    assert compare(read(real("pytest"), 1), read(real("pytest"), 2)).result == "different"


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("Error: gave up after 1200ms", "Error: gave up after 1350ms"),
        ("Error: no file /tmp/build-a8Kq2x/out", "Error: no file /tmp/build-Zp91sd/out"),
        (
            "Error: job 3f2b8c1e-0000-4000-8000-000000000001",
            "Error: job 3f2b8c1e-0000-4000-8000-000000000002",
        ),
        # In an assertion, the time may be what is wrong.
        ("AssertionError: 2024-01-01T00:00:00 != x", "AssertionError: 2025-01-01T00:00:00 != x"),
    ],
)
def test_what_may_be_noise_is_uncertain(first: str, second: str) -> None:
    assert result(trace(first), trace(second)) == "uncertain"


def test_too_little_information_is_uncertain() -> None:
    full = read(real("pytest"))
    assert compare(full, read(real("pytest"), truncated=True)).result == "uncertain"
    assert compare(read("", None), read("", None)).result == "uncertain"
    assert compare(read(""), read("")).result == "uncertain"
    assert compare(read("", None), full).result == "different"
    # Tests that are missing from cut output may still have failed.
    fewer = real("pytest").replace("FAILED test_a.py::test_deep - KeyError: 'key'\n", "")
    assert compare(full, read(fewer, truncated=True)).result == "uncertain"


def test_output_without_a_known_error_must_be_the_same_as_a_whole() -> None:
    assert result("cannot build\n", "cannot build\n") == "same"
    assert result("step 1\ncannot build\n", "step 2\ncannot build\n") == "uncertain"
    long = "\n".join(f"line {number}" for number in range(500))
    assert result(long, long) == "uncertain"


def test_a_node_file_that_crashed_is_not_the_same_as_another() -> None:
    """Node reports both only as 'test failed'."""
    crash = "✖ failing tests:\n\ntest at a.test.js:1:1\n✖ a.test.js (40.1ms)\n  'test failed'\n"
    comparison = compare(read(f"Error one\n{crash}"), read(f"Error two\n{crash}"))
    assert comparison.result == "uncertain"
    assert "without its error" in comparison.reason


def test_hidden_secrets_are_not_compared() -> None:
    text = trace("ValueError: bad token=[hidden]")
    assert result(text, text) == "uncertain"


def test_the_signature_is_not_what_decides() -> None:
    one, two = read(real("pytest")), read(real("pytest"), truncated=True)
    assert one.signature == two.signature
    assert compare(one, two).result == "uncertain"


# --- The expected error ---


@pytest.mark.parametrize(
    ("expected", "found"),
    [
        ("KeyError: 'key'", "in_failure"),
        ("test_param[a b]", "in_failure"),
        ("assert 4   ==\n3", "in_failure"),
        ("collected 5 items", "in_output"),
        ("KeyError: 'other'", "absent"),
        ("keyerror", "absent"),
    ],
)
def test_finds_the_error_that_the_user_expects(expected: str, found: str) -> None:
    output = real("pytest")
    match = find_expected(expected, output, read(output))
    assert match.found == found
    if match.evidence:
        assert match.evidence.text == output.split("\n")[match.evidence.first_line - 1]
