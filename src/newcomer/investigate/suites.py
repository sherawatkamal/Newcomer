"""Reads which tests ran and how each of them ended, and compares two runs of the same command.

Names are used only if they agree with the totals that the test runner prints itself. Otherwise the
totals are compared, and without those only the exit code.
"""

import re
import xml.etree.ElementTree as ET
from collections import Counter
from collections.abc import Iterable
from typing import Literal

from newcomer.investigate.fingerprint import fingerprint
from newcomer.investigate.schemas import (
    Execution,
    SuiteComparison,
    SuiteCounts,
    SuiteRun,
    SuiteTest,
)

JUNIT_FILE = "/run/newcomer-tests.xml"
ASK_PYTEST = f'export PYTEST_ADDOPTS="${{PYTEST_ADDOPTS:-}} --junitxml={JUNIT_FILE}"'
"""pytest names only failing tests by default. This adds a list of all, and changes nothing else.
The variable is set the same way with and without the patch. The frozen command stays as it is."""

How = Literal["passed", "failed", "skipped", "could_not_run"]
_ORDER = ("passed", "skipped", "failed", "could_not_run")


def read_suite(execution: Execution, output: str, junit: bytes | None, problem: str = "") -> SuiteRun:
    """`output` is the saved text. `junit` is the file that pytest was asked for, if there is one."""

    def result(
        level: Literal["tests", "counts", "exit_code"],
        counts: SuiteCounts = SuiteCounts(),  # noqa: B008 (can't be changed)
        tests: Iterable[SuiteTest] = (),
        names_missing: str = "",
    ) -> SuiteRun:
        return SuiteRun(
            command=execution.command,
            execution_id=execution.id,
            exit_code=execution.exit_code,
            level=level,
            counts=counts,
            tests=_numbered(tests),
            problem=problem or ("it took too long" if execution.timed_out else ""),
            names_missing=names_missing,
        )

    lines = output.split("\n")
    for totals, named in (
        (_pytest_totals(lines), _junit(junit)),
        (_node_totals(lines, "ℹ"), _node_spec(lines)),  # noqa: RUF001
        (_node_totals(lines, "#"), _node_tap(lines)),
        (_unittest_totals(lines), None),
    ):
        # One command can start a runner several times. Then the names of only one run may be left.
        if len(totals) == 1 and named is not None and _agree(totals[0], named):
            return result("tests", totals[0][0], named)
        if totals:
            return result("counts", _sum(totals), _failing(execution, output))
    if mocha := _mocha_totals(lines):
        tests = _mocha_spec(lines) if len(mocha) == 1 and not execution.truncated else None
        if tests is not None and _agree(mocha[0], tests):
            return result("tests", mocha[0][0], tests)
        why = "part of its output is missing" if execution.truncated else "its output doesn't name each test"
        return result("counts", _sum(mocha), _mocha_failures(lines), f"Mocha ran, but {why}")
    if any(_MOCHA_LINE.match(line) for line in lines):
        return result("exit_code", names_missing="Mocha ran, but its output has no totals")
    if execution.exit_code == 0 and any(re.match(r"> (?:.*[ /])?mocha\b", line) for line in lines):
        return result("exit_code", names_missing="Mocha ran, but its output doesn't name each test")
    return result("exit_code")


def _failing(execution: Execution, output: str) -> list[SuiteTest]:
    """The failing tests that the output names, read as if the command had failed."""
    found = fingerprint(execution.id, output, 1, truncated=execution.truncated)
    if found.kind not in ("pytest", "unittest", "node_test"):
        return []
    files = {"pytest": r"[^:]+", "unittest": r".*_FailedTest.*", "node_test": r"\S+ > \S+\.[cm]?[jt]sx?"}[
        found.kind
    ]
    return [
        SuiteTest(name=f.test, outcome="failed", whole_file=re.fullmatch(files, f.test) is not None)
        for f in found.failures
    ]


def _numbered(tests: Iterable[SuiteTest]) -> tuple[SuiteTest, ...]:
    """Tests can share a name. The better outcome comes first, so that their order doesn't matter."""
    seen: Counter[str] = Counter()
    result = []
    for test in sorted(tests, key=lambda test: (test.name, _ORDER.index(test.outcome))):
        seen[test.name] += 1
        count = seen[test.name]
        result.append(test.model_copy(update={"name": f"{test.name} #{count}"}) if count > 1 else test)
    return tuple(result)


Totals = tuple[SuiteCounts, int]
"""And how many suites there were, which Node counts apart from tests but prints like tests."""


def _sum(totals: list[Totals]) -> SuiteCounts:
    return SuiteCounts(**{name: sum(getattr(one, name) for one, _ in totals) for name in _ORDER})


def _agree(totals: Totals, named: list[SuiteTest]) -> bool:
    counts, suites = totals
    seen = Counter(test.outcome for test in named)
    extra = [
        seen["passed"] - counts.passed,
        seen["skipped"] - counts.skipped,
        seen["failed"] + seen["could_not_run"] - counts.failed - counts.could_not_run,
    ]
    return min(extra) >= 0 and sum(extra) == suites


# --- pytest ---

_PYTEST_TOTALS = re.compile(
    r"(?:=+ )?(?P<parts>(?:\d+ [a-z ]+, )*(?:\d+ [a-z ]+|no tests ran)) in [\d.]+s(?: \([\d:]+\))?(?: =+)?$"
)


def _pytest_totals(lines: list[str]) -> list[Totals]:
    found = []
    for line in lines:
        if not (match := _PYTEST_TOTALS.match(line)):
            continue
        parts = {name: int(count) for count, name in re.findall(r"(\d+) ([a-z ]+)", match["parts"])}
        counts = SuiteCounts(
            passed=parts.get("passed", 0) + parts.get("xpassed", 0),
            failed=parts.get("failed", 0),
            skipped=parts.get("skipped", 0) + parts.get("xfailed", 0),
            could_not_run=parts.get("error", 0) + parts.get("errors", 0),
        )
        found.append((counts, 0))
    return found


def _junit(content: bytes | None) -> list[SuiteTest] | None:
    # The repo's code could have written this file. Entities can make a small file expand to gigabytes.
    if content is None or b"<!DOCTYPE" in content or b"<!ENTITY" in content:
        return None
    try:
        root = ET.fromstring(content)
    except (ET.ParseError, ValueError, LookupError):
        return None
    tests = []
    for case in root.iter("testcase"):
        outcome: How = "passed"
        whole_file = False
        for child in case:
            if child.tag == "failure":
                outcome = "failed"
            elif child.tag == "error":
                outcome = "could_not_run"
                whole_file = child.get("message") == "collection failure"
            elif child.tag == "skipped":
                outcome = "skipped"
        name = "::".join(part for part in (case.get("classname"), case.get("name")) if part)
        tests.append(SuiteTest(name=name, outcome=outcome, whole_file=whole_file))
    return tests


# --- node --test ---


def _node_totals(lines: list[str], sign: str) -> list[Totals]:
    found: list[dict[str, int]] = []
    for line in lines:
        match = re.match(rf"{sign} (tests|suites|pass|fail|cancelled|skipped|todo) (\d+)$", line)
        if not match:
            continue
        if match[1] == "tests":
            found.append({})
        if found:
            found[-1][match[1]] = int(match[2])
    return [
        (
            SuiteCounts(
                passed=one["pass"],
                failed=one["fail"],
                skipped=one["skipped"] + one["todo"],
                could_not_run=one["cancelled"],
            ),
            one["suites"],
        )
        for one in found
        if one.keys() >= {"tests", "suites", "pass", "fail", "cancelled", "skipped", "todo"}
    ]


_SPEC_LINE = re.compile(r"(?P<indent>(?:  )*)(?P<sign>[▶✔✖﹣⚠]) (?P<title>.+)$")
_SPEC_TIME = re.compile(r" \([\d.]+m?s\)(?P<note> # .*)?$")


def _node_spec(lines: list[str]) -> list[SuiteTest] | None:
    end = next((n for n, line in enumerate(lines) if re.match(r"ℹ tests \d+$", line)), None)  # noqa: RUF001
    if end is None:
        return None
    tests: list[SuiteTest] = []
    parents: list[str] = []
    for line in lines[:end]:
        if not (match := _SPEC_LINE.match(line)):
            continue
        depth, sign = len(match["indent"]) // 2, match["sign"]
        if sign == "▶":
            parents[depth:] = [match["title"]]
            continue
        time = _SPEC_TIME.search(match["title"])
        title = match["title"][: time.start()] if time else match["title"]
        note = (time["note"] or "") if time else ""
        name = " > ".join([*parents[:depth], title])
        del parents[depth:]
        tests.append(_node_test(name, sign == "✔", sign in "﹣⚠" or " # TODO" in note))
    return tests


def _node_tap(lines: list[str]) -> list[SuiteTest] | None:
    if not any(re.match(r"TAP version 1[34]$", line) for line in lines):
        return None
    tests: list[SuiteTest] = []
    parents: list[str] = []
    for line in lines:
        if match := re.match(r"((?:    )*)# Subtest: (.*)$", line):
            parents[len(match[1]) // 4 :] = [match[2]]
        elif match := re.match(r"((?:    )*)(not )?ok \d+ - (.*?)( # (?:SKIP|TODO)\b.*)?$", line):
            depth = len(match[1]) // 4
            name = " > ".join([*parents[:depth], match[3]])
            tests.append(_node_test(name, not match[2], bool(match[4])))
    return tests


def _node_test(name: str, passed: bool, skipped: bool) -> SuiteTest:
    whole_file = not passed and re.fullmatch(r"[^>]+\.[cm]?[jt]sx?", name) is not None
    outcome: How = (
        "skipped" if skipped else "passed" if passed else "could_not_run" if whole_file else "failed"
    )
    return SuiteTest(name=name, outcome=outcome, whole_file=whole_file)


# --- Mocha ---

_MOCHA_LINE = re.compile(r"(?P<indent>(?:  )+)(?:(?P<sign>[✔✓√-]) |(?P<number>\d+)\) )(?P<title>.+)$")
_MOCHA_TOTAL = re.compile(r"  (\d+) (passing \(\d+(?:ms|s|m|h)\)|pending|failing)$")


def _mocha_totals(lines: list[str]) -> list[Totals]:
    """The same for every reporter that people read. It calls skipped tests pending as well."""
    found: list[dict[str, int]] = []
    for line in lines:
        if match := _MOCHA_TOTAL.match(line):
            what = match[2].split()[0]
            if what == "passing":
                found.append({})
            if found:
                found[-1].setdefault(what, int(match[1]))
    return [
        (SuiteCounts(passed=o["passing"], skipped=o.get("pending", 0), failed=o.get("failing", 0)), 0)
        for o in found
    ]


def _mocha_failures(lines: list[str]) -> list[SuiteTest]:
    """From the list at the end, which has the whole path of each failing test."""
    start = next((n for n, line in enumerate(lines) if re.match(r"  \d+ failing$", line)), len(lines))
    tests: list[SuiteTest] = []
    for n in range(start, len(lines)):
        match = re.match(r"  (\d+)\) (.+)$", lines[n])
        if not match or int(match[1]) != len(tests) + 1:
            continue
        path = [match[2]]
        for line in lines[n + 1 :]:
            deeper = re.match(rf" {{{5 + 2 * len(path)}}}(\S.*)$", line)
            if not deeper:
                break
            path.append(deeper[1])
        if path[-1].endswith(":"):
            tests.append(_mocha_test([*path[:-1], path[-1][:-1]], "failed"))
    return tests


def _mocha_test(path: list[str], outcome: How) -> SuiteTest:
    # A hook that fails hides the tests after it, like a file that can't be loaded.
    hook = outcome == "failed" and re.match(r'"(before|after)( all| each)" hook\b', path[-1]) is not None
    return SuiteTest(name=" > ".join(path), outcome="could_not_run" if hook else outcome, whole_file=hook)


def _mocha_spec(lines: list[str]) -> list[SuiteTest] | None:
    """The default reporter. It prints the titles of suites without any sign, so text that a test prints
    can look like one. None if it isn't certain to which suite each test belongs."""
    end = next(n for n, line in enumerate(lines) if _MOCHA_TOTAL.match(line))
    body = lines[:end]
    tests: list[SuiteTest] = []
    failing: list[SuiteTest] = []
    parents: list[str] = []
    odd = False
    """Whether something indented was printed that is neither a suite nor a test."""
    before = ""
    """What the line before was: "" (empty), "mark", "suite" or "text"."""
    for n, line in enumerate(body):
        if not line.strip():
            before = ""
            continue
        if match := _MOCHA_LINE.match(line):
            depth = len(match["indent"]) // 2 - 1
            if depth > len(parents):
                return None
            del parents[depth:]
            title = re.sub(r" \(\d+ms\)$", "", match["title"])
            if match["number"]:
                failing.append(_mocha_test([*parents, match["title"]], "failed"))
            else:
                outcome: How = "skipped" if match["sign"] == "-" else "passed"
                tests.append(_mocha_test([*parents, title], outcome))
            before = "mark"
            continue
        indent = len(line) - len(line.lstrip(" "))
        depth = indent // 2 - 1
        following = next((x for x in body[n + 1 :] if x.startswith("  ")), "")
        leads = len(following) - len(following.lstrip(" ")) == indent + 2
        if indent < 2 or indent % 2 or not leads or depth > len(parents):
            before, odd = "text", odd or indent >= 2
            continue
        # Mocha leaves a line empty before each outermost suite, except after tests outside of any.
        first = not (parents or tests or failing or odd)
        expected = (
            first or before == "" or (before == "mark" and not parents)
            if depth == 0
            else before in ("mark", "suite")
        )
        if not expected:
            before, odd = "text", True
            continue
        parents[depth:] = [line.strip()]
        before = "suite"
    if [test.name for test in failing] != [test.name for test in _mocha_failures(lines)]:
        return None
    return [*tests, *failing]


# --- unittest ---


def _unittest_totals(lines: list[str]) -> list[Totals]:
    """It prints the names of passing tests only with -v, so there are never more than totals."""
    found = []
    ran = 0
    for line in lines:
        if match := re.match(r"Ran (\d+) tests? in [\d.]+s$", line):
            ran = int(match[1])
        elif match := re.match(r"(?:OK|FAILED|NO TESTS RAN)(?: \((.*)\))?$", line):
            parts = {name: int(n) for name, n in re.findall(r"([a-z ]+)=(\d+)", match[1] or "")}
            parts = {name.strip(): count for name, count in parts.items()}
            failed = parts.get("failures", 0) + parts.get("unexpected successes", 0)
            errors = parts.get("errors", 0)
            skipped = parts.get("skipped", 0) + parts.get("expected failures", 0)
            passed = max(0, ran - failed - errors - skipped)
            counts = SuiteCounts(passed=passed, failed=failed, skipped=skipped, could_not_run=errors)
            found.append((counts, 0))
            ran = 0
    return found


# --- With and without the patch ---


def _why_unnamed(suite: SuiteRun) -> str:
    """Why its tests can't be told apart, whatever ran them. Empty if they can."""
    if suite.level == "tests":
        return ""
    if suite.names_missing:
        return suite.names_missing
    if suite.level == "counts":
        return "its output doesn't name every test"
    return "its output doesn't say which tests ran"


def _changed_places(before: SuiteRun, after: SuiteRun) -> str:
    """A name that several tests share, if one of them may now fail in the place of another."""

    def outcomes(suite: SuiteRun) -> dict[str, list[str]]:
        found: dict[str, list[str]] = {}
        for test in suite.tests:
            found.setdefault(re.sub(r" #\d+$", "", test.name), []).append(test.outcome)
        return found

    now = outcomes(after)
    for name, old in outcomes(before).items():
        if len(set(old)) > 1 and "passed" in old and set(now.get(name, ["missing"])) != {"passed"}:
            return name
    return ""


def compare_suites(before: SuiteRun, after: SuiteRun) -> SuiteComparison:
    """What passed must still pass. What failed before may go on failing. "kept" needs the name and the
    outcome of every test, from whichever runner. Less than that can show a regression, but not that there
    is none."""

    def result(
        kind: Literal["kept", "regressed", "unclear", "nothing_to_keep", "unproven"],
        reason: str,
        **more: tuple[str, ...],
    ) -> SuiteComparison:
        return SuiteComparison(
            command=before.command, before=before, after=after, result=kind, reason=reason, **more
        )

    if before.problem:
        return result("nothing_to_keep", f"It could not be used without the patch either: {before.problem}.")
    if after.problem:
        return result("unclear", f"With the patch, {after.problem}.")
    unknown = _why_unnamed(before) or _why_unnamed(after)
    one_by_one = "can't be compared one by one"
    if before.level == "exit_code":
        if before.exit_code != 0:
            return result("unproven", f"It failed before too, and its tests {one_by_one}: {unknown}.")
        if after.exit_code != 0:
            return result("regressed", f"It passed before, and now fails with code {after.exit_code}.")
        limit = "Only its exit code could be compared."
        reason = f"It still ends with exit code 0, but its tests {one_by_one}: {unknown}."
        return result("unproven", reason, limits=(limit,))
    if after.level == "exit_code" or (before.level, after.level) == ("tests", "counts"):
        if after.exit_code != 0 and before.exit_code == 0:
            return result("regressed", f"It passed before, and now fails with code {after.exit_code}.")
        return result("unclear", "With the patch, its output no longer says how each test ended.")

    old = {test.name: test for test in before.tests}
    new = {test.name: test for test in after.tests}
    by_name = before.level == after.level == "tests"
    regressions, limits = [], []
    for name, test in old.items():
        now = new[name].outcome if name in new else "missing"
        if test.outcome == "passed" and now != "passed":
            regressions.append(f"{name}: passed before, now {now.replace('_', ' ')}")
    # A file that could not be loaded hides its tests. If they fail now, they may always have.
    hidden = any(test.whole_file for test in old.values())
    unseen = []
    for name, test in new.items():
        was = old[name].outcome if name in old else "missing"
        if test.outcome not in ("failed", "could_not_run") or was in ("failed", "could_not_run", "passed"):
            continue
        if hidden and not test.whole_file:
            unseen.append(name)
        else:
            what = "is new and" if was == "missing" and by_name else f"was {was} before, and"
            regressions.append(f"{name}: {what} fails" if by_name else f"{name}: didn't fail before")
    if not regressions and after.counts.passed < before.counts.passed:
        regressions.append(f"{before.counts.passed} tests passed before, now {after.counts.passed}")
    if not regressions and before.exit_code == 0 and after.exit_code != 0:
        regressions.append(f"the command passed before, now it fails with code {after.exit_code}")
    failing = ("failed", "could_not_run")
    details: dict[str, tuple[str, ...]] = {
        "still_failing": tuple(
            name for name, t in old.items()
            if t.outcome in failing and name in new and new[name].outcome in failing
        ),
        "now_passing": tuple(
            name for name, t in new.items()
            if by_name and t.outcome == "passed" and (name not in old or old[name].outcome in failing)
        ),
    }  # fmt: skip
    if unseen:
        limits.append(f"Failing now, in files that could not be loaded before: {', '.join(unseen[:5])}.")
    if not by_name:
        limits.append("Its output doesn't name every test, so those that pass were compared by number.")
    if any(re.search(r" #\d+$", name) for name in old):
        limits.append("Some tests share a name, so one could have replaced another.")
    if regressions:
        reason = f"{len(regressions)} regression{'s' if len(regressions) > 1 else ''}: {regressions[0]}."
        return result("regressed", reason, regressions=tuple(regressions), limits=tuple(limits), **details)
    vanished = [
        name
        for name, test in old.items()
        if by_name and test.outcome in failing and not test.whole_file and name not in new
    ]
    if vanished:
        return result("unclear", f"A test that failed before is gone: {vanished[0]}.", **details)
    if not before.counts.passed:
        return result("nothing_to_keep", "No test passed before.", limits=tuple(limits), **details)
    if not by_name:
        reason = f"Before, {before.counts.passed} tests passed, and now {after.counts.passed}. But they "
        reason += f"{one_by_one}: {unknown}."
        return result("unproven", reason, limits=tuple(limits), **details)
    if name := _changed_places(before, after):
        reason = f"Tests that share a name ended differently before, so they {one_by_one}: {name}."
        return result("unproven", reason, limits=tuple(limits), **details)
    reason = f"All {before.counts.passed} tests that passed before still pass."
    if before.counts.passed == 1:
        reason = "The test that passed before still passes."
    return result("kept", reason, limits=tuple(limits), **details)
