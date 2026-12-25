"""Runs the failing command twice, each time in a new container, and decides what that shows."""

import asyncio
import shlex
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

from newcomer.errors import UserError
from newcomer.investigate.agent import diagnose
from newcomer.investigate.commands import ContainerCommands, Recorder
from newcomer.investigate.experiments import Baseline, run_plan
from newcomer.investigate.fingerprint import compare, find_expected, fingerprint
from newcomer.investigate.profile import profile_repo
from newcomer.investigate.repair import repair
from newcomer.investigate.schemas import (
    AgentBudget,
    Comparison,
    Conclusion,
    Environment,
    Execution,
    ExpectedMatch,
    ExperimentBudget,
    ExperimentPlan,
    Fingerprint,
    Investigation,
    Outcome,
    RepairBudget,
    RepairPlan,
    RepoProfile,
    ReproductionSpec,
    Run,
    RunStatus,
)
from newcomer.investigate.store import EventStore, new_id, read_investigation
from newcomer.investigate.verify import verify_repairs
from newcomer.models.types import Provider
from newcomer.repo.frozen import FrozenRepo, freeze_repo
from newcomer.sandbox.container import DockerSandbox
from newcomer.sandbox.docker_cli import docker_ok
from newcomer.sandbox.image import ensure_image
from newcomer.sandbox.prepared import remove_leftovers
from newcomer.sandbox.session import DiskLimitError
from newcomer.sandbox.slots import DEFAULT_SLOTS, SandboxSlots, open_slots
from newcomer.sandbox.types import SandboxLimits

RUNS = 2


@dataclass(frozen=True)
class Request:
    """What the user asked for. What they left out (None) comes from the profile."""

    command: str
    setup: tuple[str, ...] | None = None
    expected_error: str = ""
    regression: tuple[str, ...] | None = None
    acceptance: tuple[str, ...] = ()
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
        acceptance=request.acceptance,
        folder=request.folder,
        timeout_seconds=request.timeout_seconds,
    )
    given = {
        "command": True,
        "setup": request.setup is not None,
        "expected_error": bool(request.expected_error),
        "regression": request.regression is not None,
        "acceptance": bool(request.acceptance),
    }
    return contract, tuple(name for name, by_user in given.items() if by_user)


async def reproduce(
    path: str | Path,
    request: Request,
    store: EventStore,
    *,
    limits: SandboxLimits,
    log: Callable[[str], None],
    plan: ExperimentPlan | None = None,
    repairs: RepairPlan | None = None,
    budget: ExperimentBudget | None = None,
    at_once: int = DEFAULT_SLOTS,
    agent: Provider | None = None,
    agent_budget: AgentBudget | None = None,
    repair_budget: RepairBudget | None = None,
    investigation_id: str | None = None,
) -> Investigation:
    """After the failure was reproduced, runs the plan's experiments and then verifies the repairs.
    With `agent`, that model investigates instead of following a plan. With `repair_budget` as well,
    it then looks for a repair.
    If it wasn't, there is nothing to compare them with, so neither happens.
    A caller that wants to follow the events chooses the id with new_id()."""
    known = {hypothesis.id for hypothesis in plan.hypotheses} if plan else set()
    for given_repair in repairs.repairs if repairs else ():
        if given_repair.hypothesis_id and given_repair.hypothesis_id not in known:
            raise UserError(f"A repair names the hypothesis {given_repair.hypothesis_id}, but there is none.")
    mode = "diagnose" if plan or agent else "reproduce"
    if repairs or (agent and repair_budget):
        mode = "repair"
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

        work = _Reproduction(
            repo, profile, contract, image_id, store, slots, log, investigation_id or new_id()
        )
        log(f"Investigation {work.id}")
        work.record(
            "investigation_started",
            repo=repo.root.name,
            mode=mode,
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
            if conclusion.outcome != "reproduced":
                for given_plan, kind in ((plan, "experiments_stopped"), (repairs, "repairs_stopped")):
                    if given_plan:
                        work.record(kind, reason="The failure was not reproduced.")
                plan = repairs = agent = None
            original = next((run.fingerprint for run in runs if run.fingerprint), None)
            baseline = Baseline(repo, profile, contract, image_id, original) if original else None
            if plan and baseline:
                await run_plan(
                    plan,
                    baseline,
                    work.recorder,
                    budget=budget or ExperimentBudget(),
                    limits=limits,
                    at_once=at_once,
                    log=log,
                )
            if agent and baseline:
                first = next(run for run in runs if run.fingerprint)
                await diagnose(
                    agent,
                    baseline,
                    first,
                    work.recorder,
                    budget=budget or ExperimentBudget(),
                    agent_budget=agent_budget or AgentBudget(),
                    limits=limits,
                    at_once=at_once,
                    log=log,
                )
                if repair_budget:
                    await repair(
                        agent, baseline, first, work.recorder, budget=repair_budget, limits=limits, log=log
                    )
            if repairs and baseline:
                await verify_repairs(repairs, baseline, work.recorder, limits=limits, log=log)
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
        investigation_id: str,
    ) -> None:
        self.id = investigation_id
        self.repo, self.profile, self.contract, self.image_id = repo, profile, contract, image_id
        self.recorder = Recorder(store, self.id)
        self.record = self.recorder.record
        self.slots, self.log = slots, log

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
        self.commands = ContainerCommands(
            sandbox,
            whole.contract,
            whole.recorder,
            owner={"run": number},
            prefix=f"run{number}",
            memory_mb=whole.slots.plan.memory_mb,
            log=lambda line: whole.log(f"Run {number}: {line}"),
        )

    async def work(self) -> Run:
        contract, commands = self.whole.contract, self.commands
        await self.sandbox.copy_in(self.whole.repo.tar())
        await commands.session.prepare_repo()
        for command in contract.setup:
            execution, _ = await commands.run("setup", command)
            if execution.exit_code != 0:
                await self._environment()
                if killed := await commands.out_of_memory():
                    return self._result("resource_limit", killed)
                status: RunStatus = "setup_timed_out" if execution.timed_out else "setup_failed"
                return self._result(status, command)
        environment = await self._environment()

        execution, output = await commands.run("target", contract.command)
        if execution.exit_code == 0:
            return self._result("passed", environment=environment)
        found = fingerprint(execution.id, output, execution.exit_code, truncated=execution.truncated)
        expected = find_expected(contract.expected_error, output, found) if contract.expected_error else None
        self.whole.record("failure_fingerprinted", run=self.number, fingerprint=found, expected=expected)
        status, detail = await self._classify(execution, found, expected)
        return self._result(status, detail, environment, found, expected)

    async def _environment(self) -> Environment:
        return await self.commands.environment(self.whole.profile, self.whole.image_id)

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
            executions=tuple(self.commands.executions),
            environment=environment,
            fingerprint=found,
            expected=expected,
        )

    async def _classify(
        self, execution: Execution, found: Fingerprint, expected: ExpectedMatch | None
    ) -> tuple[RunStatus, str]:
        if killed := await self.commands.out_of_memory():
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
