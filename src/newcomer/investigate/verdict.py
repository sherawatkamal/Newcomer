"""Decides if a repair is verified. Pure functions: the same records always give the same answer."""

import re
from collections.abc import Collection, Sequence

from newcomer.investigate.evaluate import judge_target
from newcomer.investigate.experiments import MANIFESTS, is_test_runner
from newcomer.investigate.fingerprint import find_expected, fingerprint
from newcomer.investigate.policy import LIMITS
from newcomer.investigate.schemas import (
    Check,
    Environment,
    Execution,
    Fingerprint,
    RegressionBaseline,
    ReproductionSpec,
    SuiteComparison,
    SuiteRun,
    Verdict,
)

ALWAYS = (
    "Verified means that the patch meets this contract. It doesn't prove that the patch is right: tests "
    "can miss a mistake, and code can pretend to succeed. A person should read it.",
    "Each command ran once with the patch, so a test that fails only sometimes can mislead.",
    "It ran only with the versions that are installed here. Others that the project allows may differ.",
    *LIMITS,
)

_RUNTIME_FILES = re.compile(r"\.python-version|\.nvmrc|\.node-version|\.tool-versions|runtime\.txt")
_NETWORK = re.compile(
    r"Temporary failure in name resolution|Could not resolve|NewConnectionError|ReadTimeoutError"
    r"|ConnectionResetError|\b(?:ECONNRESET|ECONNREFUSED|ETIMEDOUT|ENOTFOUND|EAI_AGAIN)\b"
)


def changes_setup(path: str) -> bool:
    """Whether a change to this file may change what gets installed."""
    name = path.rpartition("/")[2]
    return bool(MANIFESTS.fullmatch(name) or _RUNTIME_FILES.fullmatch(name))


def check_setup(execution: Execution, output: str, edited: Collection[str], killed: str) -> Check:
    """For a setup command that failed with the patch, but worked without it."""

    def check(result: str, detail: str) -> Check:
        return Check.model_validate(
            {"name": "setup", "result": result, "detail": detail, "execution_id": execution.id}
        )

    failed = f"The setup command {execution.command!r}"
    if killed or execution.timed_out:
        return check("unclear", f"{failed} did not finish: {killed or 'it took too long'}.")
    if _NETWORK.search(output):
        return check("unclear", f"{failed} failed, and its output speaks of network problems.")
    if any(changes_setup(path) for path in edited):
        return check("failed", f"{failed} worked before, but fails with the patch.")
    return check("unclear", f"{failed} failed, although the patch doesn't change what it installs.")


def compare_environments(
    before: Environment, after: Environment, edited: Collection[str], same_shell: bool
) -> tuple[Check, tuple[str, ...], tuple[str, ...]]:
    """The check, the differences, and limits. Only a patched list of dependencies explains them."""
    differences = []
    if before.system != after.system:
        differences.append(f"system: {before.system} -> {after.system}")
    for name in sorted(before.runtimes.keys() | after.runtimes.keys()):
        old, new = before.runtimes.get(name, "none"), after.runtimes.get(name, "none")
        if old != new:
            differences.append(f"{name}: {old} -> {new}")
    limits = []
    for language in sorted(before.packages.keys() | after.packages.keys()):
        one, two = before.packages.get(language, {}), after.packages.get(language, {})
        for name in sorted(one.keys() | two.keys()):
            old, new = one.get(name, "none"), two.get(name, "none")
            # After the "+" may be a commit or a date, which differ in every container.
            if old.split("+")[0] != new.split("+")[0]:
                differences.append(f"{name}: {old} -> {new}")
                if is_test_runner(name):
                    limits.append(f"The patch changes {name}, which runs or supports the tests.")
    if unknown := sorted({*before.unknown, *after.unknown}):
        limits.append(f"Could not be read, so not compared: {', '.join(unknown)}.")
    explained = any(changes_setup(path) for path in edited)
    if not same_shell:
        detail = "After the setup, the shell has other variables or functions than without the patch."
        return Check(name="environment", result="unclear", detail=detail), tuple(differences), tuple(limits)
    if differences and not explained:
        detail = f"The environment differs, and the patch doesn't explain it: {differences[0]}."
        return Check(name="environment", result="unclear", detail=detail), tuple(differences), tuple(limits)
    detail = "The same as without the patch."
    if differences:
        detail = f"{len(differences)} differences, in a patch that changes what is installed."
    return Check(name="environment", result="passed", detail=detail), tuple(differences), tuple(limits)


def check_target(
    contract: ReproductionSpec,
    before: SuiteRun,
    original: Fingerprint,
    execution: Execution,
    output: str,
    after: SuiteRun,
    edited: Collection[str],
) -> Check:
    """Is the original failure gone? An exit code of 0 is needed, but isn't enough."""

    def check(result: str, detail: str) -> Check:
        return Check.model_validate(
            {"name": "target", "result": result, "detail": detail, "execution_id": execution.id}
        )

    if after.problem:
        return check("unclear", f"The failing command did not finish: {after.problem}.")
    if execution.exit_code != 0:
        found = fingerprint(execution.id, output, execution.exit_code, truncated=execution.truncated)
        expected = find_expected(contract.expected_error, output, found) if contract.expected_error else None
        _, reason, _ = judge_target(execution, found, expected, original, edited)
        return check("failed", reason)

    failing = after.counts.failed + after.counts.could_not_run
    if failing:
        return check("failed", f"It ends with exit code 0, but {failing} of its tests fail.")
    if before.level != "exit_code":
        if after.level == "exit_code":
            return check("unclear", "It ends with exit code 0, but no longer says which tests ran.")
        if not after.counts.passed:
            return check("failed", "It ends with exit code 0, but no test passed.")
        broken = [t for t in before.tests if t.outcome in ("failed", "could_not_run")]
        if before.level == after.level == "tests":
            now = {test.name: test.outcome for test in after.tests}
            for test in broken:
                if not test.whole_file and now.get(test.name) != "passed":
                    how = "is skipped now" if test.name in now else "no longer exists"
                    return check("failed", f"The failing test {how}, so it wasn't repaired: {test.name}.")
        if after.counts.passed <= before.counts.passed:
            return check("unclear", "It passes, but not with more passing tests than before.")
        # Without names, a failing test that is gone shows only in the total.
        fewer = sum(after.counts.model_dump().values()) < sum(before.counts.model_dump().values())
        if fewer and not any(test.whole_file for test in broken):
            return check("unclear", "It passes, but runs fewer tests than before.")
    found = fingerprint(execution.id, output, 0, truncated=execution.truncated)
    old_text = [f"{f.error_type}: {f.raw_message}".split("\n")[0] for f in original.failures if f.error_type]
    if original.kind == "unrecognized" and original.output and found.output == original.output:
        return check("unclear", "It ends with exit code 0, but prints the same as when it failed.")
    for text in [*([contract.expected_error] if contract.expected_error else []), *old_text]:
        if find_expected(text, output, found).found != "absent":
            return check("unclear", f"It ends with exit code 0, but its output still contains {text!r}.")
    return check("passed", "The failing command passes now.")


def check_regression(suite: SuiteComparison) -> Check:
    result = {"kept": "passed", "regressed": "failed", "unclear": "unclear"}.get(suite.result, "unavailable")
    return Check.model_validate(
        {
            "name": "regression",
            "result": result,
            "detail": f"{suite.command}: {suite.reason}",
            "execution_id": suite.after.execution_id,
        }
    )


def check_acceptance(before: SuiteRun, after: SuiteRun) -> Check:
    """Must succeed with the patch, whatever it did before. That it couldn't pass before, because of the
    failure, is no excuse: this is what tells a repair from one that only stops the error."""

    def check(result: str, detail: str) -> Check:
        return Check.model_validate(
            {
                "name": "acceptance",
                "result": result,
                "detail": f"{after.command}: {detail}",
                "execution_id": after.execution_id,
            }
        )

    if after.problem:
        return check("unclear", f"With the patch, {after.problem}.")
    if after.exit_code in (126, 127):
        return check("unclear", "The check itself could not be started.")
    failing = after.counts.failed + after.counts.could_not_run
    if after.exit_code != 0 or failing:
        how = f"{failing} of its tests fail" if failing else f"it ends with exit code {after.exit_code}"
        was = "It passed before" if before.exit_code == 0 else "It failed before too"
        return check("failed", f"The behavior you asked for is not there: {how}. {was}.")
    if after.level != "exit_code" and not after.counts.passed:
        return check("unclear", "It ends with exit code 0, but no test ran.")
    return check("passed", "It passes." if before.exit_code == 0 else "It passes now, and failed before.")


def decide(
    checks: Sequence[Check], baseline: RegressionBaseline, suites: Sequence[SuiteComparison] = ()
) -> tuple[Verdict, str]:
    """The first rule that fits decides. No exit code gets a say of its own here.

    Verified needs every comparison to be complete: one that names each test doesn't make up for another
    that can't. That is the same for all test runners."""
    # In an environment that differs for unknown reasons, neither success nor failure means much.
    for check in checks:
        if check.name == "environment" and check.result == "unclear":
            return "inconclusive", check.detail
    for result, verdict in (("failed", "rejected"), ("unclear", "inconclusive")):
        for check in checks:
            if check.result == result:
                return ("rejected" if verdict == "rejected" else "inconclusive"), check.detail
    if not any(check.name == "target" and check.result == "passed" for check in checks):
        return "inconclusive", "The failing command was not checked."
    gone = "The original failure is gone"
    accepted = sum(check.name == "acceptance" for check in checks)
    if accepted:
        gone += f", your {'check' if accepted == 1 else f'{accepted} checks'} of the behavior passed"
    unusable = [suite for suite in baseline.regression if suite.problem]
    if unusable:
        return "target_resolved", (
            f"{gone}, but {unusable[0].command!r} could not be used to look for regressions: "
            f"{unusable[0].problem}."
        )
    if unproven := next((suite for suite in suites if suite.result == "unproven"), None):
        return "target_resolved", (
            f"{gone}, but whether the rest still works was shown only in part. "
            f"{unproven.command}: {unproven.reason}"
        )
    if not any(suite.result == "kept" for suite in suites):
        return "target_resolved", (
            f"{gone}, but nothing that passed before could show whether something else broke."
        )
    return "verified", f"{gone}, and every test that passed before still passes."
