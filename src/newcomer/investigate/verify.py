"""Checks repairs from scratch. No model takes part, and nothing of the experiments is used.

For each candidate: the policy, then a patch that Git makes in a container where none of the repo's
code has run, then a new container from the base image, in which exactly that saved patch is applied
and the contract's own commands are run.
"""

import asyncio
import contextlib
import hashlib
import os
import shlex
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Literal

from newcomer.investigate.commands import ContainerCommands, Recorder
from newcomer.investigate.experiments import Baseline, NotAppliedError, make_edit, read_shell
from newcomer.investigate.fingerprint import compare, fingerprint
from newcomer.investigate.policy import Policy
from newcomer.investigate.schemas import (
    CandidateSource,
    Check,
    Environment,
    Execution,
    Patch,
    RegressionBaseline,
    RepairCandidate,
    RepairPlan,
    RepairProposal,
    SuiteComparison,
    SuiteRun,
    Verdict,
    VerificationResult,
    Violation,
)
from newcomer.investigate.store import read_investigation
from newcomer.investigate.suites import ASK_PYTEST, JUNIT_FILE, compare_suites, read_suite
from newcomer.investigate.verdict import (
    ALWAYS,
    check_acceptance,
    check_regression,
    check_setup,
    check_target,
    compare_environments,
    decide,
)
from newcomer.redact import redact
from newcomer.sandbox.container import DockerSandbox
from newcomer.sandbox.session import REPO_DIR, DiskLimitError
from newcomer.sandbox.slots import SandboxSlots, open_slots
from newcomer.sandbox.types import SandboxLimits

_PATCH_FILE = "/run/newcomer-repair.patch"
_NUMBERS_FILE = "/run/newcomer-repair.numbers"
_DIFF = "git diff --no-ext-diff --no-textconv --no-renames --no-color --text --full-index"
_AUTHOR = "-c user.name='Project Author' -c user.email=author@example.com"
_MAX_REPORT_BYTES = 20_000_000

_Shell = tuple[dict[str, str], str]


class _Unusable(Exception):
    """The unpatched repo gives nothing to compare a repair with."""


@dataclass
class _Verification:
    """What is known so far about one candidate."""

    candidate: RepairCandidate
    base_image_id: str
    started: float = field(default_factory=time.monotonic)
    patch: Patch | None = None
    applied: bool = False
    checks: list[Check] = field(default_factory=list)
    violations: list[Violation] = field(default_factory=list)
    suites: list[SuiteComparison] = field(default_factory=list)
    differences: tuple[str, ...] = ()
    limits: list[str] = field(default_factory=list)

    @property
    def edited(self) -> set[str]:
        return {edit.path for edit in self.candidate.proposal.edits}

    def result(self, verdict: Verdict, reason: str) -> VerificationResult:
        limits = [*self.limits, *(limit for suite in self.suites for limit in suite.limits)]
        if verdict in ("verified", "verified_without_regression_tests"):
            limits += ALWAYS
        return VerificationResult(
            candidate_id=self.candidate.id,
            verdict=verdict,
            reason=reason,
            checks=tuple(self.checks),
            base_image_id=self.base_image_id,
            snapshot_sha256=self.candidate.snapshot_sha256,
            contract_sha256=self.candidate.contract_sha256,
            patch_sha256=self.patch.sha256 if self.patch and self.applied else "",
            violations=tuple(self.violations),
            suites=tuple(self.suites),
            environment_differences=self.differences,
            limits=tuple(dict.fromkeys(limits)),
            seconds=round(time.monotonic() - self.started, 2),
        )


async def verify_repairs(
    plan: RepairPlan,
    baseline: Baseline,
    recorder: Recorder,
    *,
    limits: SandboxLimits,
    log: Callable[[str], None],
) -> list[VerificationResult]:
    """One after the other. The baseline is made once, and only if a candidate gets that far."""
    verifier = await open_verifier(baseline, recorder, limits=limits, log=log)
    candidates = [verifier.receive(proposal) for proposal in plan.repairs]
    return [await verifier.verify(candidate) for candidate in candidates]


async def open_verifier(
    baseline: Baseline, recorder: Recorder, *, limits: SandboxLimits, log: Callable[[str], None]
) -> "Verifier":
    contract = baseline.contract
    commands = len(contract.setup) + 1 + len(contract.regression) + len(contract.acceptance)
    limits = replace(limits, lifetime_seconds=int(contract.timeout_seconds * commands) + 900)
    return Verifier(baseline, recorder, await open_slots(limits, 1), log)


class Verifier:
    def __init__(
        self, baseline: Baseline, recorder: Recorder, slots: SandboxSlots, log: Callable[[str], None]
    ) -> None:
        self.baseline, self.recorder, self.slots, self.log = baseline, recorder, slots, log
        repo = baseline.repo
        self.policy = Policy(baseline.contract, [file.path for file in repo.files], repo.read)
        self._regression: _Measured | None = None
        self.unusable = ""
        """Why nothing can be compared here, whatever the patch."""
        self._received = 0

    def receive(
        self, proposal: RepairProposal, source: CandidateSource = "given", *, based_on: str = ""
    ) -> RepairCandidate:
        """Saved before anything of it runs."""
        self._received += 1
        candidate = RepairCandidate(
            id=f"fix{self._received}",
            proposal=proposal,
            snapshot_sha256=self.baseline.repo.sha256,
            contract_sha256=self.baseline.contract.sha256,
            source=source,
            based_on=based_on,
        )
        self.recorder.record("repair_received", candidate=candidate)
        return candidate

    async def check(
        self, proposal: RepairProposal, source: CandidateSource, *, based_on: str
    ) -> VerificationResult:
        return await self.verify(self.receive(proposal, source, based_on=based_on))

    async def verify(self, candidate: RepairCandidate) -> VerificationResult:
        work = _Verification(candidate, self.baseline.base_image_id)
        try:
            verdict, reason = await self._verify(work)
        except asyncio.CancelledError:
            self.recorder.record(
                "verification_cancelled",
                repair=candidate.id,
                checks=[check.model_dump(mode="json") for check in work.checks],
            )
            raise
        except _Unusable as error:
            verdict, reason = "inconclusive", str(error)
        except DiskLimitError as error:
            verdict, reason = "inconclusive", f"{error} --disk allows more."
        except sqlite3.Error:
            raise  # nothing can be saved any more
        except Exception as error:
            verdict, reason = "error", f"The verification broke: {error or type(error).__name__}"
        result = work.result(verdict, reason)
        self.recorder.record("verification_finished", repair=candidate.id, result=result)
        self.log(f"{candidate.id}: {verdict.replace('_', ' ')}. {reason}")
        self._update_hypothesis(candidate, result)
        return result

    async def _verify(self, work: _Verification) -> tuple[Verdict, str]:
        candidate = work.candidate
        self.log(f"{candidate.id}: checking the policy and making the patch")
        if violations := self.policy.check_repair(candidate.proposal.edits):
            return self._refused(work, violations)
        try:
            content = await self._make_patch(work)
        except NotAppliedError as error:
            work.checks.append(Check(name="patch", result="failed", detail=str(error)))
            return "rejected", str(error)
        assert work.patch
        if violations := self.policy.check_patch(work.edited, work.patch.files, work.patch.lines):
            return self._refused(work, violations)
        detail = f"Nothing protected is changed. {work.patch.lines} lines in {', '.join(work.patch.files)}."
        work.checks.append(Check(name="policy", result="passed", detail=detail))
        self.recorder.record("policy_checked", repair=candidate.id, violations=[])

        before = await self._baseline()
        async with self.slots.sandbox(self.baseline.base_image_id) as sandbox:
            self.recorder.record(
                "verification_started",
                repair=candidate.id,
                container=sandbox.name,
                image_id=self.baseline.base_image_id,
                snapshot_sha256=self.baseline.repo.sha256,
            )
            commands = self._commands(sandbox, candidate.id)
            await sandbox.copy_in(self.baseline.repo.tar())
            await commands.session.prepare_repo()
            await self._apply(work, sandbox, content)
            return await self._check(work, commands, before)

    def _refused(self, work: _Verification, violations: list[Violation]) -> tuple[Verdict, str]:
        work.violations += violations
        work.checks.append(Check(name="policy", result="failed", detail=violations[0].reason))
        self.recorder.record(
            "policy_checked",
            repair=work.candidate.id,
            violations=[violation.model_dump(mode="json") for violation in violations],
        )
        return "rejected", violations[0].reason

    def _commands(self, sandbox: DockerSandbox, name: str) -> ContainerCommands:
        return ContainerCommands(
            sandbox,
            self.baseline.contract,
            self.recorder,
            owner={"repair": name},
            prefix=name,
            memory_mb=self.slots.plan.memory_mb,
            log=lambda line: self.log(f"{name}: {line}"),
        )

    # --- The patch ---

    async def _make_patch(self, work: _Verification) -> dict[str, bytes]:
        """Git makes it, in a container of its own. Returns what the files must contain afterwards."""
        repo = self.baseline.repo
        async with self.slots.sandbox(self.baseline.base_image_id) as sandbox:
            commands = self._commands(sandbox, work.candidate.id)
            await sandbox.copy_in(repo.tar())
            await commands.session.prepare_repo()
            for edit in work.candidate.proposal.edits:
                await make_edit(sandbox, edit)
            await _must_run(
                sandbox, f"{_DIFF} HEAD > {_PATCH_FILE} && {_DIFF} --numstat -z HEAD > {_NUMBERS_FILE}"
            )
            content = await _read(sandbox, _PATCH_FILE)
            numbers = (await _read(sandbox, _NUMBERS_FILE)).decode("utf-8", "surrogateescape")
        entries = [entry.split("\t", 2) for entry in numbers.split("\0") if entry]
        text = content.decode("utf-8", "replace")
        name = f"{self.recorder.id}-{work.candidate.id}.patch"
        _save(patches_folder(self.recorder.store.path) / name, content)
        work.patch = Patch(
            sha256=hashlib.sha256(content).hexdigest(),
            file=name,
            files=tuple(path for _, _, path in entries),
            lines=sum(int(count) for added, removed, _ in entries for count in (added, removed)),
            seems_secret=redact(text) != text,
        )
        self.recorder.record("patch_created", repair=work.candidate.id, patch=work.patch)

        # Only data here. This is what the patch will be held to.
        expected: dict[str, bytes] = {}
        for edit in work.candidate.proposal.edits:
            old = expected.get(edit.path) or repo.read(edit.path)
            expected[edit.path] = old.replace(edit.old.encode(), edit.new.encode(), 1)
        return expected

    async def _apply(self, work: _Verification, sandbox: DockerSandbox, expected: dict[str, bytes]) -> None:
        """Applies the file that was saved, read again from the disk. None of the repo's code ran yet."""
        assert work.patch
        content = (patches_folder(self.recorder.store.path) / work.patch.file).read_bytes()
        if hashlib.sha256(content).hexdigest() != work.patch.sha256:
            raise RuntimeError("the saved patch is no longer the one that was made")
        await sandbox.write_file(_PATCH_FILE, content)
        await _must_run(
            sandbox,
            f"echo '{work.patch.sha256}  {_PATCH_FILE}' | sha256sum --check --quiet"
            f" && git apply --whitespace=nowarn {_PATCH_FILE}"
            f" && git add -A -f && git {_AUTHOR} commit -q --amend --no-edit",
        )
        for path, wanted in expected.items():
            if await _read(sandbox, f"{REPO_DIR}/{path}") != wanted:
                raise RuntimeError(f"after applying the patch, {path} isn't what was proposed")
        work.applied = True
        work.checks.append(
            Check(name="patch", result="passed", detail="The saved patch was applied, checked by its hash.")
        )
        self.recorder.record(
            "patch_applied", repair=work.candidate.id, sha256=work.patch.sha256, files=list(work.patch.files)
        )

    # --- Running the contract ---

    async def _baseline(self) -> "_Measured":
        """The same commands without a patch, also from the base image. Made only once."""
        if self.unusable:
            raise _Unusable(self.unusable)
        if self._regression:
            return self._regression
        contract = self.baseline.contract
        self.log("baseline: running the contract without a patch")
        try:
            async with self.slots.sandbox(self.baseline.base_image_id) as sandbox:
                self.recorder.record("baseline_started", container=sandbox.name)
                commands = self._commands(sandbox, "baseline")
                await sandbox.copy_in(self.baseline.repo.tar())
                await commands.session.prepare_repo()
                measured = await self._measure(commands)
        except _SetupFailed as error:
            raise self._cannot_compare(f"the setup command {error.execution.command!r} failed") from None
        target = measured.suites[0]
        first = 1 + len(contract.regression)
        regression, acceptance = measured.suites[1:first], measured.suites[first:]
        execution, output = measured.target
        if target.problem:
            raise self._cannot_compare(f"the failing command did not finish: {target.problem}")
        if target.exit_code == 0:
            raise self._cannot_compare("the failing command passed")
        found = fingerprint(execution.id, output, execution.exit_code, truncated=execution.truncated)
        comparison = compare(self.baseline.original, found)
        if comparison.result == "different":
            raise self._cannot_compare(f"it failed in another way. {comparison.reason.rstrip('.')}")
        limits = []
        if comparison.result == "uncertain":
            limits.append(f"Without the patch, the failure may differ from the first. {comparison.reason}")
        if not contract.regression and target.level == "exit_code":
            limits.append("There are no regression commands. --check adds one.")
        if measured.touched:
            touched = ", ".join(sorted(measured.touched)[:5])
            limits.append(f"The commands change protected files even without a patch: {touched}.")
        measured.record = RegressionBaseline(
            target=target,
            regression=tuple(regression),
            acceptance=tuple(acceptance),
            fingerprint=found,
            environment=measured.environment,
            limits=tuple(limits),
        )
        self.recorder.record("baseline_recorded", baseline=measured.record)
        self._regression = measured
        return measured

    def _cannot_compare(self, why: str) -> _Unusable:
        self.unusable = f"Without any patch, {why}, so there is nothing to compare with."
        self.recorder.record("baseline_failed", reason=self.unusable)
        return _Unusable(self.unusable)

    async def _measure(self, commands: ContainerCommands, work: "_Verification | None" = None) -> "_Measured":
        """Setup, failing command, regression commands, checks of the behavior. Exactly the same with and
        without a patch."""
        contract, sandbox = self.baseline.contract, commands.sandbox
        for command in contract.setup:
            execution, output = await commands.run("setup", command)
            if execution.exit_code != 0:
                raise _SetupFailed(execution, output, await commands.out_of_memory())
        environment = await commands.environment(self.baseline.profile, self.baseline.base_image_id)
        await commands.session.run(ASK_PYTEST, timeout_seconds=30)
        shell = await read_shell(sandbox)
        if work:
            self.recorder.record("clean_environment_prepared", repair=work.candidate.id)
        # What installing did, before the failing command gets to run.
        violations = await self.policy.check_copy(
            await sandbox.changes(), sandbox.read_tree, when="before_target"
        )
        suites = []
        target = None
        everything: list[tuple[Literal["target", "regression", "acceptance"], str]] = [
            ("target", contract.command),
            *(("regression", command) for command in contract.regression),
            *(("acceptance", command) for command in contract.acceptance),
        ]
        for role, command in everything:
            await sandbox.exec(f"rm -f {JUNIT_FILE}", timeout_seconds=20)
            execution, output = await commands.run(role, command)
            killed = await commands.out_of_memory() if execution.exit_code != 0 else ""
            suites.append(read_suite(execution, output, await _report(sandbox), killed))
            target = target or (execution, output)
        assert target
        violations += await self.policy.check_copy(
            await sandbox.changes(), sandbox.read_tree, when="after_target"
        )
        return _Measured(environment, shell, target, suites, violations)

    async def _check(
        self, work: _Verification, commands: ContainerCommands, before: "_Measured"
    ) -> tuple[Verdict, str]:
        name, contract = work.candidate.id, self.baseline.contract
        assert before.record
        work.limits += before.record.limits
        try:
            now = await self._measure(commands, work)
        except _SetupFailed as error:
            work.checks.append(check_setup(error.execution, error.output, work.edited, error.killed))
            return decide(work.checks, before.record)
        work.checks.append(Check(name="setup", result="passed", detail="Installed from scratch."))
        check, work.differences, limits = compare_environments(
            before.environment, now.environment, work.edited, _same_shell(before.shell, now.shell)
        )
        work.checks.append(check)
        work.limits += limits

        execution, output = now.target
        original = before.record.fingerprint
        target = check_target(
            contract, before.suites[0], original, execution, output, now.suites[0], work.edited
        )
        work.checks.append(target)
        self.recorder.record("target_checked", repair=name, check=target, suite=now.suites[0])
        for number, (one, two) in enumerate(zip(before.suites, now.suites, strict=True)):
            # The failing command itself is also compared, if it runs tests: others in it passed before.
            if number == 0 and one.level == "exit_code":
                continue
            if number > len(contract.regression):
                check = check_acceptance(one, two)
                work.checks.append(check)
                self.recorder.record("acceptance_checked", repair=name, check=check, suite=two)
                continue
            suite = compare_suites(one, two)
            work.suites.append(suite)
            check = check_regression(suite)
            work.checks.append(check)
            self.recorder.record("regression_checked", repair=name, check=check, comparison=suite)

        work.violations += [v for v in now.violations if v.path not in before.touched]
        if work.violations:
            detail = f"While running, it broke the policy. {work.violations[0].reason}"
            work.checks.append(Check(name="policy", result="failed", detail=detail))
            for violation in work.violations:
                self.recorder.record("policy_violation", repair=name, violation=violation)
        return decide(work.checks, before.record)

    def _update_hypothesis(self, candidate: RepairCandidate, result: VerificationResult) -> None:
        name = candidate.proposal.hypothesis_id
        if not name or result.verdict not in ("verified", "verified_without_regression_tests"):
            return
        known = read_investigation(self.recorder.store, self.recorder.id).hypotheses
        status = next((state.status for state in known if state.hypothesis.id == name), None)
        verified = result.verdict == "verified"
        if status and status != "repair_verified" and (verified or status != "target_resolved"):
            did = "made the failing command pass in a new container. Nothing showed if the rest still works."
            if verified:
                did = "met the contract in a new container."
            self.recorder.record(
                "hypothesis_status_updated",
                hypothesis=name,
                before=status,
                status="repair_verified" if verified else "target_resolved",
                reason=f"{candidate.id}, which is based on it, {did}",
                because_of=candidate.id,
            )


@dataclass
class _Measured:
    environment: Environment
    shell: _Shell
    target: tuple[Execution, str]
    suites: list[SuiteRun]
    """The failing command first."""
    violations: list[Violation]
    record: RegressionBaseline | None = None

    @property
    def touched(self) -> set[str]:
        """Protected files that the commands themselves change."""
        return {violation.path for violation in self.violations}


class _SetupFailed(Exception):
    def __init__(self, execution: Execution, output: str, killed: str) -> None:
        super().__init__(execution.command)
        self.execution, self.output, self.killed = execution, output, killed


def _same_shell(one: _Shell, two: _Shell) -> bool:
    """HOSTNAME is the container's id."""
    left, right = ({k: v for k, v in shell[0].items() if k != "HOSTNAME"} for shell in (one, two))
    return left == right and one[1] == two[1]


async def _must_run(sandbox: DockerSandbox, command: str) -> None:
    """For our own commands, before any code of the repo ran."""
    done = await sandbox.exec(f"cd {shlex.quote(REPO_DIR)} && {command}", timeout_seconds=60)
    if done.exit_code != 0:
        raise RuntimeError(f"Git could not handle the patch: {done.stderr.strip() or done.stdout.strip()}")


async def _read(sandbox: DockerSandbox, path: str) -> bytes:
    entry = await sandbox.look_at(path)
    if entry is None or entry.kind != "file":
        raise RuntimeError(f"{path} is not a file in the container")
    return entry.content


async def _report(sandbox: DockerSandbox) -> bytes | None:
    with contextlib.suppress(RuntimeError):  # too large: then the totals are used
        entry = await sandbox.look_at(JUNIT_FILE, max_bytes=_MAX_REPORT_BYTES)
        if entry and entry.kind == "file":
            return entry.content
    return None


def patches_folder(database: Path) -> Path:
    return database.parent / "patches"


def _save(path: Path, content: bytes) -> None:
    """Exactly as it is, because a changed patch doesn't apply. So only the user may read it."""
    path.parent.mkdir(mode=0o700, exist_ok=True)
    with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as file:
        file.write(content)
