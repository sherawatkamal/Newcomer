"""Runs experiments: each in its own container, all from the same prepared image.

Whoever proposes an experiment names a change and a prediction. This code applies the change,
runs the failing command of the contract, checks the files, and decides what came out.
"""

import asyncio
import json
import posixpath
import re
import shlex
import sqlite3
from collections import Counter
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Any, Literal

from packaging.utils import canonicalize_name

from newcomer.investigate.commands import ContainerCommands, Recorder
from newcomer.investigate.evaluate import (
    COULD_NOT_RUN,
    check_prediction,
    hypothesis_status,
    judge_output,
    judge_target,
    last_line,
    target_evidence,
)
from newcomer.investigate.fingerprint import compare, find_expected, fingerprint
from newcomer.investigate.policy import LIMITS, Policy, check_shell, new_files, shell_state
from newcomer.investigate.schemas import (
    Change,
    Comparison,
    Edit,
    Environment,
    Evidence,
    Execution,
    Experiment,
    ExperimentBudget,
    ExperimentOutcome,
    ExperimentPlan,
    ExperimentResult,
    Fingerprint,
    Hypothesis,
    HypothesisStatus,
    Intervene,
    Observe,
    OutputExpectation,
    Prediction,
    Proposal,
    RepoProfile,
    ReproductionSpec,
    SetPackage,
    SetRuntime,
    SetVariable,
    TargetExpectation,
    Timing,
    Violation,
)
from newcomer.repo.frozen import FrozenRepo
from newcomer.sandbox.container import DockerSandbox, FileInContainer
from newcomer.sandbox.prepared import PreparedImage, prepared_image
from newcomer.sandbox.session import REPO_DIR, DiskLimitError
from newcomer.sandbox.slots import DEFAULT_SLOTS, SandboxSlots, open_slots
from newcomer.sandbox.types import SandboxLimits

_SHELL_FILES = "/run/shell-session"
_EDIT_FILE = "/run/newcomer-edit.json"

_ORDER = {"edit": 0, "runtime": 1, "package": 2, "variable": 3}
"""A new runtime has no packages, and setup may install others. So these go in this order."""

MANIFESTS = re.compile(
    r"(.*requirements.*\.(txt|in)|pyproject\.toml|setup\.(py|cfg)|package(-lock)?\.json|npm-shrinkwrap\.json"
    r"|uv\.lock|poetry\.lock|constraints.*\.txt)",
    re.IGNORECASE,
)
"""An edit to one of these has an effect only after the setup ran again."""

_TEST_RUNNERS = {"pytest", "jest", "vitest", "mocha", "pluggy", "unittest2", "nose2", "ava", "tap"}

_DOES_NOT_FIT = 64
"""An exit code that neither Python nor Docker uses, so a broken container isn't blamed on the edit."""

# Runs inside the container, with Debian's own Python: experiments can't change its version.
_APPLY_EDIT = f"""
import json, os, sys
def refuse(reason):
    print(reason)
    sys.exit({_DOES_NOT_FIT})
edit = json.load(open({_EDIT_FILE!r}))
path = os.path.join({REPO_DIR!r}, edit["path"])
if os.path.realpath(path) != path or not os.path.isfile(path):
    refuse("it is not a plain file in the repo")
with open(path, "rb+") as file:
    content = file.read()
    count = content.count(edit["old"].encode())
    if count != 1:
        refuse(f"the text to replace occurs {{count}} times, not once")
    file.seek(0)
    file.write(content.replace(edit["old"].encode(), edit["new"].encode()))
    file.truncate()
"""


class ExperimentsStopped(Exception):
    """Experiments make no sense here, for a reason that is no fault of ours."""


class ProposalError(ValueError):
    """A hypothesis or experiment refers to something that doesn't exist."""


@dataclass(frozen=True)
class Baseline:
    """What was reproduced. Every experiment is compared with it."""

    repo: FrozenRepo
    profile: RepoProfile
    contract: ReproductionSpec
    base_image_id: str
    original: Fingerprint


async def run_plan(
    plan: ExperimentPlan,
    baseline: Baseline,
    recorder: Recorder,
    *,
    budget: ExperimentBudget,
    limits: SandboxLimits,
    at_once: int = DEFAULT_SLOTS,
    log: Callable[[str], None],
) -> None:
    """Prepares the image, and runs all experiments of the plan as one round."""
    deadline = asyncio.get_running_loop().time() + budget.total_seconds
    limits = replace(limits, lifetime_seconds=int(budget.total_seconds) + 900)
    slots = await open_slots(limits, at_once)
    recorder.record(
        "experiments_planned",
        budget=budget,
        containers_at_once=slots.plan.slots,
        memory_mb=slots.plan.memory_mb,
    )
    timer = asyncio.timeout_at(deadline)
    stopped = ""
    try:
        async with AsyncExitStack() as stack:
            async with timer:
                laboratory = await stack.enter_async_context(
                    open_laboratory(
                        baseline, recorder, budget=budget, slots=slots, deadline=deadline, log=log
                    )
                )
            for hypothesis in plan.hypotheses:
                laboratory.add_hypothesis(hypothesis)
            await laboratory.run_round(plan.experiments)
    except (ExperimentsStopped, ProposalError) as error:
        stopped = str(error)
    except (RuntimeError, OSError) as error:  # a TimeoutError is an OSError too
        stopped = f"The containers for the experiments could not be used: {error}"
        if timer.expired():
            stopped = (
                f"The {budget.total_seconds:g} s for experiments were over before the first could start."
            )
    if stopped:
        # The failure was still reproduced, so that result stands.
        recorder.record("experiments_stopped", reason=stopped)
        log(f"Experiments stopped: {stopped}")


@asynccontextmanager
async def open_laboratory(
    baseline: Baseline,
    recorder: Recorder,
    *,
    budget: ExperimentBudget,
    slots: SandboxSlots,
    deadline: float,
    log: Callable[[str], None],
) -> "AsyncIterator[Laboratory]":
    """Saves the repo with its setup done, and checks that the failure is there as well.

    The failing command never ran in the container that is saved.
    """
    repo, contract = baseline.repo, baseline.contract
    async with AsyncExitStack() as stack:
        log("Preparing the image for the experiments")
        async with slots.sandbox(baseline.base_image_id) as sandbox:
            recorder.record("preparation_started", container=sandbox.name)
            commands = _commands(sandbox, baseline, recorder, slots, "prepare", log)
            await sandbox.copy_in(repo.tar())
            await commands.session.prepare_repo()
            for command in contract.setup:
                execution, _ = await commands.run("setup", command)
                if execution.exit_code != 0:
                    raise ExperimentsStopped(f"The setup command {command!r} failed this time.")
            environment = await commands.environment(baseline.profile, baseline.base_image_id)
            image = await stack.enter_async_context(
                prepared_image(
                    sandbox,
                    investigation_id=recorder.id,
                    snapshot_sha256=repo.sha256,
                    lifetime_seconds=slots.limits.lifetime_seconds,
                )
            )
        recorder.record(
            "environment_prepared",
            image=image.name,
            image_id=image.image_id,
            base_image_id=baseline.base_image_id,
            snapshot_sha256=repo.sha256,
            environment=environment,
        )
        policy = Policy(contract, [file.path for file in repo.files], repo.read)
        control, usual = await _control(baseline, recorder, slots, image, policy, log)
        yield Laboratory(
            baseline, recorder, budget, slots, deadline, image, policy, control, usual, environment, log
        )


async def _control(
    baseline: Baseline,
    recorder: Recorder,
    slots: SandboxSlots,
    image: PreparedImage,
    policy: Policy,
    log: Callable[[str], None],
) -> tuple[Fingerprint, frozenset[str]]:
    """The failing command without any change. Without this, a failure that disappears only
    because of how we prepare containers would look like a successful experiment."""
    contract = baseline.contract
    async with slots.sandbox(image.image_id) as sandbox:
        recorder.record("control_started", container=sandbox.name)
        commands = _commands(sandbox, baseline, recorder, slots, "control", log)
        execution, output = await commands.run("target", contract.command)
        if execution.exit_code == 0:
            raise ExperimentsStopped("The failing command passes in the prepared image without any change.")
        if killed := await commands.out_of_memory():
            raise ExperimentsStopped(f"In the control run, {killed}.")
        found = fingerprint(execution.id, output, execution.exit_code, truncated=execution.truncated)
        changes = await sandbox.changes()
        violations = await policy.check_changes(
            changes, sandbox.look_at, when="after_target", usual=new_files(changes)
        )
    comparison = compare(baseline.original, found)
    recorder.record("control_finished", fingerprint=found, comparison=comparison)
    if violations:
        raise ExperimentsStopped(
            "The failing command itself changes protected files, so experiments can't be checked. "
            + violations[0].reason
        )
    if comparison.result == "different":
        raise ExperimentsStopped(f"In the prepared image it fails differently. {comparison.reason}")
    return found, new_files(changes)


def _commands(
    sandbox: DockerSandbox,
    baseline: Baseline,
    recorder: Recorder,
    slots: SandboxSlots,
    name: str,
    log: Callable[[str], None],
) -> ContainerCommands:
    return ContainerCommands(
        sandbox,
        baseline.contract,
        recorder,
        owner={"experiment": name},
        prefix=name,
        memory_mb=slots.plan.memory_mb,
        log=lambda line: log(f"{name}: {line}"),
    )


@dataclass
class _Attempt:
    """What is known so far about an experiment, so that nothing is lost if it stops."""

    experiment: Experiment
    queued_at: datetime
    started_at: datetime | None = None
    evidence: tuple[Evidence, ...] = ()
    fingerprint: Fingerprint | None = None
    comparison: Comparison | None = None
    violations: list[Violation] = field(default_factory=list)
    changed_files: tuple[str, ...] = ()
    limits: tuple[str, ...] = ()
    execution: Execution | None = None
    """The failing command or the observation, once it ran."""
    done: ExperimentResult | None = None

    def result(
        self,
        outcome: ExperimentOutcome,
        reason: str,
        prediction: Prediction = "undecided",
        duplicate_of: str = "",
    ) -> ExperimentResult:
        now = datetime.now(UTC)
        return ExperimentResult(
            experiment_id=self.experiment.id,
            hypothesis_id=self.experiment.proposal.hypothesis_id,
            outcome=outcome,
            prediction=prediction,
            reason=reason,
            evidence=self.evidence,
            fingerprint=self.fingerprint,
            comparison=self.comparison,
            violations=tuple(self.violations),
            changed_files=self.changed_files,
            timing=Timing(
                queued_at=self.queued_at,
                started_at=self.started_at,
                finished_at=now,
                queue_seconds=round(((self.started_at or now) - self.queued_at).total_seconds(), 3),
                run_seconds=round((now - self.started_at).total_seconds(), 3) if self.started_at else 0,
            ),
            duplicate_of=duplicate_of,
            limits=self.limits,
        )


class NotAppliedError(Exception):
    pass


class Laboratory:
    """Runs rounds of experiments. Those of one round don't see each other's results."""

    def __init__(
        self,
        baseline: Baseline,
        recorder: Recorder,
        budget: ExperimentBudget,
        slots: SandboxSlots,
        deadline: float,
        image: PreparedImage,
        policy: Policy,
        control: Fingerprint,
        usual: frozenset[str],
        environment: Environment,
        log: Callable[[str], None],
    ) -> None:
        self.baseline, self.recorder, self.budget, self.slots = baseline, recorder, budget, slots
        self.image, self.policy, self.control, self.environment = image, policy, control, environment
        self._usual, self._deadline, self._log = usual, deadline, log
        self._hypotheses: dict[str, HypothesisStatus] = {}
        self._results: list[tuple[Proposal, ExperimentResult]] = []
        self._first: dict[str, _Attempt] = {}
        """The experiment that really ran, for each different thing that was tried."""
        self._asked: set[tuple[str, str, str]] = set()
        self._scheduled = 0
        self._counted: Counter[str] = Counter()

    def left(self, kind: Literal["intervene", "observe"]) -> int:
        """How many experiments of this kind may still run."""
        most = self.budget.max_experiments if kind == "intervene" else self.budget.max_observations
        return most - self._counted[kind]

    def runs_nothing_new(self, proposal: Proposal) -> bool:
        """Whether the same thing was tried before. Then it costs nothing to ask again."""
        return duplicate_key(proposal) in self._first

    @property
    def results(self) -> list[tuple[Proposal, ExperimentResult]]:
        return list(self._results)

    def add_hypothesis(self, hypothesis: Hypothesis) -> None:
        if hypothesis.id in self._hypotheses:
            raise ProposalError(f"there already is a hypothesis {hypothesis.id}")
        for output in hypothesis.based_on:
            if self.recorder.store.output(self.recorder.id, output) is None:
                raise ProposalError(f"{hypothesis.id} is based on {output}, but there is no such output")
        self._hypotheses[hypothesis.id] = "proposed"
        self.recorder.record("hypothesis_proposed", hypothesis=hypothesis)

    @property
    def statuses(self) -> dict[str, HypothesisStatus]:
        return dict(self._hypotheses)

    async def run_round(self, proposals: Sequence[Proposal]) -> list[ExperimentResult]:
        """All at the same time, as far as there are slots. One that fails doesn't stop the others."""
        for proposal in proposals:
            if proposal.hypothesis_id not in self._hypotheses:
                raise ProposalError(f"there is no hypothesis {proposal.hypothesis_id}")
        # Everything is saved before the first one starts, so no prediction can know a result
        # of its own round.
        attempts = [self._schedule(proposal) for proposal in proposals]
        shared = [attempt for attempt, other in attempts if isinstance(other, _Attempt)]
        known = {id(attempt) for attempt in self._first.values() if attempt.done}
        try:
            async with asyncio.TaskGroup() as group:
                for attempt, other in attempts:
                    if not isinstance(other, _Attempt):
                        group.create_task(self._supervise(attempt, other))
        except asyncio.CancelledError:
            for attempt in shared:
                self._cancelled(attempt)
            raise
        for attempt, other in attempts:
            if isinstance(other, _Attempt):
                self._finish(attempt, self._share(attempt, other, known=id(other) in known))
        return [attempt.done for attempt, _ in attempts if attempt.done]

    def _share(self, attempt: _Attempt, first: _Attempt, *, known: bool) -> ExperimentResult:
        """Judges what another experiment showed by this one's own prediction. Nothing runs again.

        All of it happened in the same investigation: same files, same prepared image, same contract.
        """
        done, name = first.done, first.experiment.id
        assert done
        for field_name in ("evidence", "fingerprint", "comparison", "violations", "changed_files", "limits"):
            setattr(attempt, field_name, getattr(first, field_name))
        if done.outcome in COULD_NOT_RUN or not first.execution:
            return attempt.result(done.outcome, f"The same as {name}. {done.reason}", duplicate_of=name)
        if known:
            reason = (
                f"{name} already did exactly this, so nothing ran again. Its result was known before this "
                f"prediction was written, so it can't confirm or contradict it. {done.reason}"
            )
            return attempt.result(done.outcome, reason, duplicate_of=name)
        expectation = attempt.experiment.proposal.expectation
        output = self.recorder.store.output(self.recorder.id, first.execution.id) or ""
        if isinstance(expectation, OutputExpectation):
            outcome, prediction, reason = judge_output(expectation, first.execution, output)
        else:
            found = done.fingerprint
            error_found = bool(
                expectation.error
                and found
                and find_expected(expectation.error, output, found).found == "in_failure"
            )
            outcome = done.outcome
            prediction, reason = check_prediction(expectation, outcome, error_found)
        return attempt.result(outcome, f"Shares the run of {name}. {reason}", prediction, duplicate_of=name)

    def _schedule(self, proposal: Proposal) -> tuple[_Attempt, "ExperimentResult | _Attempt | None"]:
        """Decides at once if it must run (None), has a result, or shares that of another."""
        self._scheduled += 1
        experiment = Experiment(
            id=f"exp{self._scheduled}",
            proposal=proposal,
            snapshot_sha256=self.image.snapshot_sha256,
            prepared_image_id=self.image.image_id,
            contract_sha256=self.baseline.contract.sha256,
            budget=self.budget,
        )
        attempt = _Attempt(experiment, datetime.now(UTC))
        self.recorder.record("experiment_scheduled", experiment=experiment)

        key = duplicate_key(proposal)
        asked = (key, proposal.hypothesis_id, proposal.expectation.model_dump_json())
        if earlier := self._first.get(key):
            name = earlier.experiment.id
            if asked in self._asked:
                reason = f"{name} already did this for the same hypothesis and with the same prediction."
                return attempt, attempt.result("duplicate", reason, duplicate_of=name)
            self._asked.add(asked)
            return attempt, earlier
        kind = proposal.action.kind
        if self.left(kind) <= 0:
            what = "experiments" if kind == "intervene" else "observations"
            reason = f"All {self._counted[kind]} {what} of the budget were used."
            return attempt, attempt.result("budget_exhausted", reason)
        self._counted[kind] += 1
        self._first[key] = attempt
        self._asked.add(asked)
        if violations := self.policy.check_proposal(proposal):
            self._violated(attempt, violations)
            return attempt, attempt.result("invalid", f"Refused before it ran. {violations[0].reason}")
        return attempt, None

    async def _supervise(self, attempt: _Attempt, refusal: ExperimentResult | None) -> ExperimentResult:
        timer = asyncio.timeout_at(self._deadline)
        if refusal:
            return self._finish(attempt, refusal)
        try:
            async with timer:
                result = await self._perform(attempt)
        except asyncio.CancelledError:
            self._cancelled(attempt)
            raise
        except DiskLimitError as error:
            result = attempt.result("resource_limit", str(error))
        except sqlite3.Error:
            raise  # nothing can be saved any more, so going on makes no sense
        except Exception as error:
            if timer.expired():
                reason = f"The {self.budget.total_seconds:g} s for all experiments were over."
                result = attempt.result("budget_exhausted", reason)
            else:
                result = attempt.result("infrastructure_error", str(error) or type(error).__name__)
                # It says nothing, so the same experiment may be tried again.
                self._first.pop(duplicate_key(attempt.experiment.proposal), None)
        return self._finish(attempt, result)

    def _cancelled(self, attempt: _Attempt) -> None:
        stopped = attempt.result("cancelled", "It was stopped before it finished.")
        self.recorder.record("experiment_cancelled", experiment=attempt.experiment.id, result=stopped)

    def _finish(self, attempt: _Attempt, result: ExperimentResult) -> ExperimentResult:
        attempt.done = result
        self.recorder.record("experiment_completed", experiment=result.experiment_id, result=result)
        self._log(f"{result.experiment_id}: {result.outcome.replace('_', ' ')}. {result.reason}")
        self._results.append((attempt.experiment.proposal, result))
        name = result.hypothesis_id
        status, reason = hypothesis_status([(p, r) for p, r in self._results if r.hypothesis_id == name])
        if status != self._hypotheses[name]:
            self.recorder.record(
                "hypothesis_status_updated",
                hypothesis=name,
                before=self._hypotheses[name],
                status=status,
                reason=reason,
                because_of=result.experiment_id,
            )
            self._hypotheses[name] = status
        return result

    def _violated(self, attempt: _Attempt, violations: Sequence[Violation]) -> None:
        for violation in violations:
            attempt.violations.append(violation)
            self.recorder.record("policy_violation", experiment=attempt.experiment.id, violation=violation)

    # --- One experiment ---

    async def _perform(self, attempt: _Attempt) -> ExperimentResult:
        name, action = attempt.experiment.id, attempt.experiment.proposal.action

        def got_slot() -> None:
            attempt.started_at = datetime.now(UTC)

        async with self.slots.sandbox(self.image.image_id, on_slot=got_slot) as sandbox:
            started = attempt.started_at
            assert started
            self.recorder.record(
                "experiment_started",
                experiment=name,
                container=sandbox.name,
                image_id=self.image.image_id,
                slot_at=started.isoformat(),
                queue_seconds=round((started - attempt.queued_at).total_seconds(), 3),
            )
            commands = _commands(sandbox, self.baseline, self.recorder, self.slots, name, self._log)
            if isinstance(action, Observe):
                return await self._observe(attempt, commands, action)
            return await self._intervene(attempt, commands, action)

    async def _observe(
        self, attempt: _Attempt, commands: ContainerCommands, action: Observe
    ) -> ExperimentResult:
        expectation = attempt.experiment.proposal.expectation
        assert isinstance(expectation, OutputExpectation)
        if action.changes and (problem := await self._make_changes(attempt, commands, action.changes)):
            return problem
        # What the changes left. The command may not touch these files either.
        changed = [path for path in attempt.changed_files if self.policy.is_tracked(path)]
        already = {path: await commands.sandbox.look_at(f"{REPO_DIR}/{path}") for path in changed}
        execution, output = await commands.run(
            "observation", action.command, timeout_seconds=self.budget.command_seconds
        )
        attempt.execution = execution
        outcome, prediction, reason = judge_output(expectation, execution, output)
        found = expectation.contains if expectation.contains in output else ""
        attempt.evidence = (
            Evidence(source="observation", summary=reason, ref=last_line(execution, output, found)),
        )
        attempt.limits = ("An observation can support a hypothesis, but never prove a cause.", *LIMITS)
        self._observed(attempt)
        if killed := await commands.out_of_memory():
            return attempt.result("resource_limit", f"In this experiment, {killed}.")
        if not await self._files_are_fine(attempt, commands.sandbox, "after_target", already=already):
            return attempt.result("invalid", attempt.violations[0].reason)
        return attempt.result(outcome, reason, prediction)

    async def _intervene(
        self, attempt: _Attempt, commands: ContainerCommands, action: Intervene
    ) -> ExperimentResult:
        contract, sandbox = self.baseline.contract, commands.sandbox
        expectation = attempt.experiment.proposal.expectation
        assert isinstance(expectation, TargetExpectation)
        if problem := await self._make_changes(attempt, commands, action.changes):
            return problem

        # Always the contract's own command: a proposal has no field for it.
        execution, output = await commands.run("target", contract.command)
        attempt.execution = execution
        error_found = False
        expected = None
        if execution.exit_code != 0:
            found = fingerprint(execution.id, output, execution.exit_code, truncated=execution.truncated)
            attempt.fingerprint = found
            if contract.expected_error:
                expected = find_expected(contract.expected_error, output, found)
            if expectation.error:
                error_found = find_expected(expectation.error, output, found).found == "in_failure"
        edited = {change.path for change in action.changes if isinstance(change, Edit)}
        outcome, reason, attempt.comparison = judge_target(
            execution, attempt.fingerprint, expected, self.control, edited
        )
        attempt.evidence = target_evidence(execution, output, attempt.fingerprint)
        attempt.limits = _limits(outcome, action)
        self._observed(attempt)
        if execution.exit_code != 0 and (killed := await commands.out_of_memory()):
            return attempt.result("resource_limit", f"In this experiment, {killed}.")
        if not await self._files_are_fine(attempt, sandbox, "after_target"):
            return attempt.result("invalid", f"This is not evidence. {attempt.violations[0].reason}")
        prediction, why = check_prediction(expectation, outcome, error_found)
        return attempt.result(outcome, f"{reason} {why}", prediction)

    async def _make_changes(
        self, attempt: _Attempt, commands: ContainerCommands, changes: Sequence[Change]
    ) -> ExperimentResult | None:
        """Makes and checks them. Returns a result only if the experiment can't go on."""
        sandbox = commands.sandbox
        shell_before = await read_shell(sandbox)
        try:
            await self._apply_all(attempt, commands, changes)
        except NotAppliedError as error:
            if killed := await commands.out_of_memory():
                return attempt.result("resource_limit", f"In this experiment, {killed}.")
            return attempt.result("not_applied", str(error))

        # What installing did, before the repo's own code gets to run.
        fine = await self._files_are_fine(attempt, sandbox, "before_target")
        if left_behind := check_shell(shell_before, await read_shell(sandbox), attempt.experiment.proposal):
            self._violated(attempt, left_behind)
        if not fine or left_behind:
            reason = f"The command was not run. {attempt.violations[0].reason}"
            return attempt.result("invalid", reason)
        return None

    def _observed(self, attempt: _Attempt) -> None:
        self.recorder.record(
            "observation_recorded",
            experiment=attempt.experiment.id,
            evidence=[evidence.model_dump(mode="json") for evidence in attempt.evidence],
            fingerprint=attempt.fingerprint,
            comparison=attempt.comparison,
        )

    async def _files_are_fine(
        self,
        attempt: _Attempt,
        sandbox: DockerSandbox,
        when: Any,
        *,
        already: Mapping[str, FileInContainer | None] | None = None,
    ) -> bool:
        changes = await sandbox.changes()
        attempt.changed_files = tuple(self.policy.changed_files(changes)[:200])
        violations = await self.policy.check_changes(
            changes,
            sandbox.look_at,
            when=when,
            observing=already is not None,
            already=already or {},
            usual=self._usual,
        )
        self._violated(attempt, violations)
        return not violations

    # --- Changes ---

    async def _apply_all(
        self, attempt: _Attempt, commands: ContainerCommands, wanted: Sequence[Change]
    ) -> None:
        contract, name = self.baseline.contract, attempt.experiment.id
        changes = sorted(wanted, key=lambda change: _ORDER[change.kind])

        def applied(change: Change, detail: str) -> None:
            self.recorder.record("intervention_applied", experiment=name, change=change, detail=detail)

        async def install(command: str) -> None:
            execution, _ = await commands.run(
                "intervention", command, timeout_seconds=self.budget.command_seconds
            )
            if execution.exit_code != 0:
                how = "took too long" if execution.timed_out else f"failed with code {execution.exit_code}"
                raise NotAppliedError(f"The change could not be made: {command!r} {how}.")

        for change in changes:
            if isinstance(change, Edit):
                await make_edit(commands.sandbox, change)
                applied(change, f"edited {change.path}")
        runtimes = [change for change in changes if isinstance(change, SetRuntime)]
        for change in runtimes:
            await install(f"mise use --global --quiet {change.language}@{change.version}")
        manifests = any(
            isinstance(c, Edit) and MANIFESTS.fullmatch(posixpath.basename(c.path)) for c in changes
        )
        if runtimes or manifests:
            replaced = "|".join(change.language for change in runtimes)
            for command in contract.setup:
                if replaced and re.match(rf"mise use .*\b({replaced})@", command):
                    continue  # it would undo the change
                execution, _ = await commands.run("setup", command)
                if execution.exit_code != 0:
                    raise NotAppliedError(f"After the change, the setup command {command!r} failed.")
        for change in changes:
            if isinstance(change, SetPackage):
                await install(_install(change))
            elif isinstance(change, SetVariable):
                await install(f"export {change.name}={shlex.quote(change.value)}")
                applied(change, f"set {change.name}")

        installing = [change for change in changes if isinstance(change, SetPackage | SetRuntime)]
        if installing or manifests:
            languages = tuple(
                dict.fromkeys([*self.baseline.profile.languages, *(c.language for c in installing)])
            )
            profile = self.baseline.profile.model_copy(update={"languages": languages})
            environment = await commands.environment(profile, self.baseline.base_image_id)
            for change in installing:
                applied(change, _check_installed(change, environment))


async def make_edit(sandbox: DockerSandbox, edit: Edit) -> None:
    await sandbox.write_file(_EDIT_FILE, json.dumps(edit.model_dump()))
    done = await sandbox.exec(
        f"/usr/bin/python3 -I -c {shlex.quote(_APPLY_EDIT)}; code=$?; rm -f {_EDIT_FILE}; exit $code",
        timeout_seconds=30,
    )
    if done.exit_code == _DOES_NOT_FIT:
        raise NotAppliedError(f"The edit of {edit.path} could not be made: {done.stdout.strip()}.")
    if done.exit_code != 0:
        raise RuntimeError(f"the container could not edit {edit.path}: {done.stderr.strip() or 'no answer'}")


def _install(change: SetPackage) -> str:
    if change.language == "python":
        return f"python -m pip install {shlex.quote(f'{change.name}=={change.version}')}"
    # --no-save leaves package.json and the lockfile as they are.
    return f"npm install --no-save {shlex.quote(f'{change.name}@{change.version}')}"


def _check_installed(change: SetPackage | SetRuntime, environment: Environment) -> str:
    """An installer that says it succeeded isn't enough: another version may still be in use."""
    if isinstance(change, SetRuntime):
        there = environment.runtimes.get(change.language, "")
        if f"{there}.".startswith(f"{change.version}."):
            return f"{change.language} is {there}"
        raise NotAppliedError(
            f"{change.language} is {there or 'unknown'} after the change, not {change.version}."
        )
    packages = environment.packages.get(change.language, {})
    wanted = _package_name(change)
    there = next((v for name, v in packages.items() if _name(change.language, name) == wanted), "")
    if there != change.version:
        raise NotAppliedError(
            f"{change.name} is {there or 'not listed'} after the change, not {change.version}."
        )
    return f"{change.name} is {there}"


def _package_name(change: SetPackage) -> str:
    return _name(change.language, change.name)


def _name(language: str, name: str) -> str:
    return str(canonicalize_name(name)) if language == "python" else name


async def read_shell(sandbox: DockerSandbox) -> tuple[dict[str, str], str]:
    """Read from outside, because a function could replace the command that prints them."""
    texts = []
    for name in ("vars", "functions"):
        entry = await sandbox.look_at(f"{_SHELL_FILES}/{name}")
        if entry is None or entry.kind != "file":
            raise RuntimeError("the shell's state can't be read")
        texts.append(entry.content.decode("utf-8", "replace"))
    return shell_state(texts[0], texts[1])


def duplicate_key(proposal: Proposal) -> str:
    """The same for experiments that surely do the same, whatever they expect and for any hypothesis.

    Everything else about them is the same anyway: image, files and failing command. Never compare
    keys of two investigations.
    """
    action = proposal.action
    does = [change.model_dump(mode="json") for change in action.changes]
    for change, data in zip(action.changes, does, strict=True):
        if isinstance(change, SetPackage):
            data["name"] = _package_name(change)
    # Edits stay in their order, because one may build on another. The others are independent
    # only between kinds, which are always applied in the same order.
    does.sort(key=lambda data: _ORDER[data["kind"]])
    command = action.command.strip() if isinstance(action, Observe) else ""
    return json.dumps([action.kind, command, does], sort_keys=True)


def _limits(outcome: ExperimentOutcome, action: Intervene) -> tuple[str, ...]:
    limits = []
    if outcome == "target_passes":
        limits.append(
            "That an experiment removed the failure is evidence for the hypothesis, not proof of a unique "
            "root cause, and not a verified repair: experiments don't run the regression commands."
        )
    names = [c.name for c in action.changes if isinstance(c, SetPackage) and is_test_runner(c.name)]
    if names:
        limits.append(f"It changed {', '.join(names)}, which runs or supports the tests.")
    return (*limits, *LIMITS)


def is_test_runner(name: str) -> bool:
    return name.lower() in _TEST_RUNNERS or name.lower().startswith(("pytest-", "pytest_"))
