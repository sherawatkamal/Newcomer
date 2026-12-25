"""Runs the failing command twice, each time in a new container, and decides what that shows."""

import asyncio
import json
import shlex
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from newcomer.errors import UserError
from newcomer.investigate.fingerprint import compare, find_expected, fingerprint
from newcomer.investigate.profile import profile_repo
from newcomer.investigate.schemas import (
    Comparison,
    Conclusion,
    Environment,
    Execution,
    ExpectedMatch,
    Fingerprint,
    Investigation,
    Outcome,
    Record,
    RepoProfile,
    ReproductionSpec,
    Run,
    RunStatus,
)
from newcomer.investigate.store import EventStore, new_id, read_investigation
from newcomer.repo.frozen import FrozenRepo, freeze_repo
from newcomer.sandbox.container import DockerSandbox
from newcomer.sandbox.docker_cli import docker_ok
from newcomer.sandbox.image import ensure_image
from newcomer.sandbox.prepared import remove_leftovers
from newcomer.sandbox.session import REPO_DIR, DiskLimitError, ShellSession
from newcomer.sandbox.slots import SandboxSlots, open_slots
from newcomer.sandbox.types import SandboxLimits

RUNS = 2


@dataclass(frozen=True)
class Request:
    """What the user asked for. What they left out (None) comes from the profile."""

    command: str
    setup: tuple[str, ...] | None = None
    expected_error: str = ""
    regression: tuple[str, ...] | None = None
    folder: str = "."
    timeout_seconds: float = 300


def freeze_contract(request: Request, profile: RepoProfile) -> tuple[ReproductionSpec, tuple[str, ...]]:
    """The contract, and which of its parts the user gave."""
    setup = request.setup if request.setup is not None else profile.setup
    if setup is None:
        raise UserError(
            f"{profile.setup_note}\nSay how to set it up with --setup (once per command), or pass --no-setup."
        )
    regression = request.regression
    if regression is None:
        regression = tuple(command for command in profile.regression if command != request.command)
    contract = ReproductionSpec(
        setup=setup,
        command=request.command,
        expected_error=request.expected_error,
        regression=regression,
        folder=request.folder,
        timeout_seconds=request.timeout_seconds,
    )
    given = {
        "command": True,
        "setup": request.setup is not None,
        "expected_error": bool(request.expected_error),
        "regression": request.regression is not None,
    }
    return contract, tuple(name for name, by_user in given.items() if by_user)


async def reproduce(
    path: str | Path,
    request: Request,
    store: EventStore,
    *,
    limits: SandboxLimits,
    log: Callable[[str], None],
) -> Investigation:
    with freeze_repo(path) as repo:
        for warning in repo.warnings:
            log(f"Note: {warning}")
        folder = request.folder
        if folder != "." and not any(file.path.startswith(f"{folder}/") for file in repo.files):
            raise UserError(f"{repo.root} has no tracked files in {folder}.")
        profile = profile_repo(repo, folder)
        contract, given = freeze_contract(request, profile)

        image = await ensure_image(log)
        for leftover in await remove_leftovers():
            log(f"Removed leftover {leftover}")
        commands = len(contract.setup) + 1
        limits = replace(limits, lifetime_seconds=int(contract.timeout_seconds * commands) + 900)
        slots = await open_slots(limits, RUNS)
        image_id = await docker_ok("image", "inspect", "--format", "{{.Id}}", image)

        work = _Reproduction(repo, profile, contract, image_id, store, slots, log)
        log(f"Investigation {work.id}")
        work.record(
            "investigation_started",
            repo=repo.root.name,
            snapshot_sha256=repo.sha256,
            notes=list(repo.warnings),
            containers_at_once=slots.plan.slots,
            memory_mb=slots.plan.memory_mb,
        )
        try:
            work.record("profile_recorded", profile=profile)
            work.record("contract_frozen", contract=contract, sha256=contract.sha256, given=list(given))
            runs = await work.run_all()
            comparison = None
            if all(run.fingerprint for run in runs):
                one, two = (run.fingerprint for run in runs)
                assert one and two
                comparison = compare(one, two)
                work.record("runs_compared", comparison=comparison)
            conclusion = conclude(contract, runs, comparison)
        except asyncio.CancelledError:
            stopped = Conclusion(outcome="cancelled", reason="It was stopped before it finished.")
            work.record("finished", conclusion=stopped)
            raise
        except Exception as error:
            failed = Conclusion(outcome="error", reason=f"Newcomer itself failed: {error}")
            work.record("finished", conclusion=failed)
            raise
        work.record("finished", conclusion=conclusion)
    return read_investigation(store, work.id)


class _Reproduction:
    def __init__(
        self,
        repo: FrozenRepo,
        profile: RepoProfile,
        contract: ReproductionSpec,
        image_id: str,
        store: EventStore,
        slots: SandboxSlots,
        log: Callable[[str], None],
    ) -> None:
        self.id = new_id()
        self.repo, self.profile, self.contract, self.image_id = repo, profile, contract, image_id
        self.store, self.slots, self.log = store, slots, log

    def record(self, kind: str, **data: Any) -> None:
        plain = {k: v.model_dump(mode="json") if isinstance(v, Record) else v for k, v in data.items()}
        self.store.append(self.id, kind, plain)

    async def run_all(self) -> list[Run]:
        # If one is stopped or breaks, the group also stops the other and waits for its cleanup.
        async with asyncio.TaskGroup() as group:
            tasks = [group.create_task(self._run(number)) for number in range(1, RUNS + 1)]
        return [task.result() for task in tasks]

    async def _run(self, number: int) -> Run:
        """Problems with Docker end only this run, and never count as the failure we look for."""
        try:
            async with self.slots.sandbox(self.image_id) as sandbox:
                self.log(f"Run {number}: container {sandbox.name} started")
                self.record("run_started", run=number, container=sandbox.name)
                run = await _OneRun(self, number, sandbox).work()
        except DiskLimitError as error:
            run = Run(number=number, status="resource_limit", detail=str(error))
        except (RuntimeError, OSError) as error:
            run = Run(number=number, status="container_error", detail=str(error))
        self.record("run_finished", run=number, status=run.status, detail=run.detail)
        self.log(f"Run {number}: {run.status.replace('_', ' ')}{f': {run.detail}' if run.detail else ''}")
        return run


class _OneRun:
    def __init__(self, whole: _Reproduction, number: int, sandbox: DockerSandbox) -> None:
        self.whole, self.number, self.sandbox = whole, number, sandbox
        self.session = ShellSession(sandbox)
        self.executions: list[Execution] = []

    async def work(self) -> Run:
        contract = self.whole.contract
        await self.sandbox.copy_in(self.whole.repo.tar())
        await self.session.prepare_repo()
        for command in contract.setup:
            execution, _ = await self._execute("setup", command)
            if execution.exit_code != 0:
                await self._record_environment()
                if killed := await self._out_of_memory():
                    return self._result("resource_limit", killed)
                status: RunStatus = "setup_timed_out" if execution.timed_out else "setup_failed"
                return self._result(status, command)
        environment = await self._record_environment()

        execution, output = await self._execute("target", contract.command)
        if execution.exit_code == 0:
            return self._result("passed", environment=environment)
        found = fingerprint(execution.id, output, execution.exit_code, truncated=execution.truncated)
        expected = find_expected(contract.expected_error, output, found) if contract.expected_error else None
        self.whole.record("failure_fingerprinted", run=self.number, fingerprint=found, expected=expected)
        status, detail = await self._classify(execution, found, expected)
        return self._result(status, detail, environment, found, expected)

    def _result(
        self,
        status: RunStatus,
        detail: str = "",
        environment: Environment | None = None,
        found: Fingerprint | None = None,
        expected: ExpectedMatch | None = None,
    ) -> Run:
        return Run(
            number=self.number,
            container=self.sandbox.name,
            status=status,
            detail=detail,
            executions=tuple(self.executions),
            environment=environment,
            fingerprint=found,
            expected=expected,
        )

    async def _classify(
        self, execution: Execution, found: Fingerprint, expected: ExpectedMatch | None
    ) -> tuple[RunStatus, str]:
        if killed := await self._out_of_memory():
            return "resource_limit", killed
        if execution.timed_out:
            return "timed_out", ""
        is_expected = expected is not None and expected.found != "absent"
        if found.kind == "command_not_found" and not is_expected:
            program = found.failures[0].message
            # Only the command's own program: one that it calls may be the bug.
            if program in shlex.split(execution.command, comments=True, posix=True)[:1]:
                return "unavailable", f"{program} isn't installed"
        return "failed", ""

    async def _execute(self, role: Any, command: str) -> tuple[Execution, str]:
        contract = self.whole.contract
        identifier = f"run{self.number}-{role}" + (f"{len(self.executions) + 1}" if role == "setup" else "")
        self.whole.record("command_started", run=self.number, execution_id=identifier, command=command)
        self.whole.log(f"Run {self.number}: {command}")
        await self._enter_folder()
        # Stopping a quiet server early would change the failure.
        result = await self.session.run(command, timeout_seconds=contract.timeout_seconds, stop_servers=False)
        if result.exit_code != 0:
            await self._check_container()
        output = self.whole.store.save_output(self.whole.id, identifier, result.output)
        execution = Execution(
            id=identifier,
            role=role,
            command=command,
            exit_code=result.exit_code,
            timed_out=result.exit_code is None,
            truncated=result.truncated,
            lines=output.count("\n") + 1 if output else 0,
            seconds=round(result.seconds, 2),
        )
        self.executions.append(execution)
        self.whole.record("command_finished", run=self.number, execution=execution)
        return execution, output

    async def _check_container(self) -> None:
        """Without this, a container that stopped looks like a command that failed with code 137."""
        answer = await self.sandbox.exec("echo here", timeout_seconds=20)
        if answer.stdout.strip() != "here":
            raise RuntimeError("the container stopped while a command was running")

    async def _enter_folder(self) -> None:
        """Every command starts in the same folder. Variables and virtualenvs carry over."""
        folder = shlex.quote(f"{REPO_DIR}/{self.whole.contract.folder}")
        await self.session.run(f"cd {folder}", timeout_seconds=30)

    async def _out_of_memory(self) -> str:
        events = await self.sandbox.exec("cat /sys/fs/cgroup/memory.events", timeout_seconds=20)
        killed = dict(line.split() for line in events.stdout.splitlines() if len(line.split()) == 2)
        if killed.get("oom_kill", "0") == "0":
            return ""
        return f"something was stopped because the container has only {self.whole.slots.plan.memory_mb} MB"

    async def _record_environment(self) -> Environment:
        await self._enter_folder()
        environment = await read_environment(self.session, self.whole.profile, self.whole.image_id)
        self.whole.record("environment_recorded", run=self.number, environment=environment)
        return environment


async def read_environment(session: ShellSession, profile: RepoProfile, image_id: str) -> Environment:
    """Asks the container itself. The repo's code ran there, so this is a record and not a proof."""

    async def ask(command: str) -> str:
        result = await session.run(command, timeout_seconds=60)
        return result.output.strip() if result.exit_code == 0 else ""

    unknown = []
    system = await ask('. /etc/os-release && echo "$PRETTY_NAME, $(uname -m)"')
    runtimes: dict[str, str] = {}
    packages: dict[str, dict[str, str]] = {}
    for language in profile.languages or ("python", "node"):
        program = "python" if language == "python" else "node"
        if version := await ask(f"{program} --version"):
            runtimes[language] = version.removeprefix("Python ").removeprefix("v")
        else:
            unknown.append(f"{language} version")
        # From / so that a file in the repo, such as pip.py, isn't used by mistake.
        listing = (
            "(cd / && python -m pip list --format=json --disable-pip-version-check 2>/dev/null)"
            if language == "python"
            else "npm ls --json --depth=0 2>/dev/null; true"  # fails if a package is missing
        )
        installed = _packages(await ask(listing))
        if installed is None:
            unknown.append(f"{language} packages")
        else:
            packages[language] = installed
    return Environment(
        base_image_id=image_id, system=system, runtimes=runtimes, packages=packages, unknown=tuple(unknown)
    )


def _packages(text: str) -> dict[str, str] | None:
    """Reads the lists of pip and npm."""
    try:
        data = json.loads(text)
        if isinstance(data, list):
            return {str(item["name"]): str(item["version"]) for item in data}
        listed = data.get("dependencies", {})
        return {str(name): str(item["version"]) for name, item in listed.items() if "version" in item}
    except (ValueError, KeyError, TypeError, AttributeError):
        return None


def conclude(contract: ReproductionSpec, runs: list[Run], comparison: Comparison | None) -> Conclusion:
    """The rules of the plan, in order. The first that fits decides."""

    def having(*statuses: RunStatus) -> list[Run]:
        return [run for run in runs if run.status in statuses]

    def result(outcome: Outcome, reason: str, *limits: str) -> Conclusion:
        return Conclusion(outcome=outcome, reason=reason, limits=limits)

    total = len(runs)
    if broken := having("container_error", "unfinished"):
        return result("error", f"Run {broken[0].number} could not be carried out: {broken[0].detail}")
    if limited := having("resource_limit"):
        advice = "Try again with more: --memory for memory, --disk for disk space."
        return result("inconclusive", f"In run {limited[0].number}, {limited[0].detail}. {advice}")
    if setup := having("setup_failed", "setup_timed_out"):
        how = "took too long" if setup[0].status == "setup_timed_out" else "failed"
        return result(
            "setup_failed",
            f"The setup command {setup[0].detail!r} {how} in {len(setup)} of {total} runs, "
            "so the failing command was never reached there.",
            "This says nothing about the failure you asked about. To investigate the setup itself, "
            "pass that command as --command.",
        )
    if missing := having("unavailable"):
        return result("blocked", f"The failing command can't start: {missing[0].detail} after the setup.")
    if having("timed_out"):
        count = len(having("timed_out"))
        return result(
            "timed_out",
            f"The command was stopped after {contract.timeout_seconds:g} s in {count} of {total} runs.",
            "We can't tell whether it hangs or is only slow. --timeout allows more time.",
        )
    passed = len(having("passed"))
    if passed == total:
        return result(
            "not_reproduced",
            f"The command succeeded in {total} of {total} new containers.",
            "Your computer may differ in versions, variables, services or files that git doesn't track.",
        )
    if passed:
        return result(
            "unstable",
            f"The command failed in {total - passed} of {total} runs.",
            "Two runs are too few to say why, or how often it fails.",
        )

    # Every run failed. Is it the failure that the user means, and is it the same one?
    limits = []
    if contract.expected_error:
        matches = [run.expected.found if run.expected else "absent" for run in runs]
        absent = matches.count("absent")
        if absent and any(run.fingerprint and run.fingerprint.truncated for run in runs):
            return result(
                "inconclusive",
                "The expected error may be in the part of the output that was too long to keep.",
            )
        if absent == total:
            return result(
                "different_failure",
                f"The command failed, but without the expected error {contract.expected_error!r}.",
            )
        if absent:
            return result(
                "unstable", f"The expected error appeared in only {total - absent} of {total} runs."
            )
        if "in_output" in matches:
            limits.append("The expected text is in the output, but not in the error that we recognized.")
    else:
        limits.append(
            "No expected error was given, so nobody has confirmed that this is the failure you mean."
        )
    assert comparison
    if comparison.result == "different":
        return result("unstable", f"Both runs failed, but not in the same way. {comparison.reason}", *limits)
    if comparison.result == "uncertain":
        if not contract.expected_error:
            return result(
                "inconclusive",
                f"Both runs failed, but maybe not in the same way. {comparison.reason}",
                *limits,
            )
        limits.append(f"We can't tell if both runs failed in exactly the same way. {comparison.reason}")
        return result(
            "reproduced", f"The expected error appeared in {total} of {total} new containers.", *limits
        )
    return result(
        "reproduced", f"The command failed in the same way in {total} of {total} new containers.", *limits
    )
