"""The Diagnostic Agent: a model that investigates a reproduced failure.

The model chooses what to read, what to suspect and what to try. It never decides what an
experiment showed: the laboratory does, and judge_claim() decides what may be concluded.
"""

import asyncio
import contextlib
import re
import sqlite3
from collections.abc import Callable, Mapping, Sequence
from contextlib import AsyncExitStack
from dataclasses import dataclass, field, replace
from typing import Any, get_args

from newcomer.investigate.agent_prompts import DIAGNOSTIC_AGENT, TOOLS
from newcomer.investigate.commands import Recorder
from newcomer.investigate.evaluate import judge_claim
from newcomer.investigate.experiments import (
    Baseline,
    ExperimentsStopped,
    Laboratory,
    ProposalError,
    duplicate_key,
    open_laboratory,
)
from newcomer.investigate.schemas import (
    AgentBudget,
    Change,
    Diagnosis,
    DiagnosisClaim,
    DiagnosisOutcome,
    Edit,
    ExperimentBudget,
    ExperimentResult,
    Hypothesis,
    Intervene,
    Observe,
    Proposal,
    Run,
    reasons,
)
from newcomer.investigate.tool_loop import MAX_LINE, Refused, Stopped, ToolLoop, Usage, around, text_of
from newcomer.models.types import ContextFullError, ModelError, Provider, ToolCall, ToolReply
from newcomer.sandbox.slots import DEFAULT_SLOTS, open_slots
from newcomer.sandbox.types import SandboxLimits

MAX_REJECTED_CLAIMS = 3
MAX_LOOKS = 3
"""Observations that run one after the other without a change in between. Looking feels like progress,
but only a change can show a cause."""
MIN_HYPOTHESES = 2
"""With only one explanation, nothing is compared, and the first idea tends to win."""


async def diagnose(
    provider: Provider,
    baseline: Baseline,
    run: Run,
    recorder: Recorder,
    *,
    budget: ExperimentBudget,
    agent_budget: AgentBudget,
    limits: SandboxLimits,
    at_once: int = DEFAULT_SLOTS,
    log: Callable[[str], None],
) -> Diagnosis:
    """Always ends with a recorded diagnosis, also when it is cancelled or something breaks."""
    deadline = asyncio.get_running_loop().time() + budget.total_seconds
    usage = Usage()
    laboratory: Laboratory | None = None
    agent: _Agent | None = None

    def record(outcome: DiagnosisOutcome, reason: str, claim: DiagnosisClaim | None = None) -> Diagnosis:
        diagnosis = Diagnosis(outcome=outcome, reason=reason, claim=claim)
        recorder.record("diagnosis_recorded", diagnosis=diagnosis, usage=usage.record(provider))
        log(f"Diagnosis: {outcome.replace('_', ' ')}. {reason}")
        return diagnosis

    def standing() -> str:
        """What the experiments had shown by then, if the agent never got to say it."""
        proven = (
            [n for n, s in laboratory.statuses.items() if s == "intervention_validated"] if laboratory else []
        )
        return f" By then, experiments had validated {', '.join(proven)}." if proven else ""

    def broke(reason: str) -> Diagnosis:
        """A run whose budget is used up ends for that reason, whatever goes wrong after that."""
        if used_up := agent.used_up() if agent else "":
            return record("budget_exhausted", f"{used_up} Then: {reason}{standing()}")
        return record("error", f"{reason}{standing()}")

    timer = asyncio.timeout_at(deadline)
    try:
        async with AsyncExitStack() as stack, timer:
            slots = await open_slots(
                replace(limits, lifetime_seconds=int(budget.total_seconds) + 900), min(at_once, DEFAULT_SLOTS)
            )
            recorder.record(
                "agent_started", model=provider.settings, budget=budget, agent_budget=agent_budget,
                containers_at_once=slots.plan.slots,
            )  # fmt: skip
            laboratory = await stack.enter_async_context(
                open_laboratory(baseline, recorder, budget=budget, slots=slots, deadline=deadline, log=log)
            )
            agent = _Agent(
                provider=provider, baseline=baseline, run=run, recorder=recorder, usage=usage, log=log,
                max_turns=agent_budget.max_turns, max_tokens=agent_budget.max_tokens,
                max_tool_calls=agent_budget.max_tool_calls, laboratory=laboratory, budget=agent_budget,
                deadline=deadline,
            )  # fmt: skip
            await agent.converse()
            assert agent.accepted
            outcome, reason, claim = agent.accepted
    except asyncio.CancelledError:
        record("cancelled", f"It was stopped before it finished.{standing()}")
        raise
    except Stopped as stop:
        if stop.outcome == "error":
            return broke(str(stop))
        return record(stop.outcome, f"{stop}{standing()}")
    except ExperimentsStopped as error:
        return record("inconclusive", f"No experiment could be compared with the failure. {error}")
    except ContextFullError as error:
        return record("budget_exhausted", f"{error}{standing()}")
    except ModelError as error:
        return broke(f"The model failed: {error}")
    except sqlite3.Error:
        raise  # nothing can be saved any more
    except (RuntimeError, OSError) as error:  # a TimeoutError is an OSError too
        if timer.expired():
            minutes = f"{budget.total_seconds / 60:g} minutes"
            return record("budget_exhausted", f"The {minutes} for the investigation were over.{standing()}")
        return broke(f"The investigation broke: {error or type(error).__name__}")
    return record(outcome, reason, claim)


@dataclass(kw_only=True)
class _Agent(ToolLoop):
    who = "Agent"
    system = DIAGNOSTIC_AGENT
    tools = TOOLS
    last_tool = "finish"

    laboratory: Laboratory
    budget: AgentBudget
    deadline: float
    abandoned: set[str] = field(default_factory=set)
    news: list[str] = field(default_factory=list)
    """Hypotheses proposed or abandoned since the last round."""
    last_round: list[str] = field(default_factory=list)
    looks: int = 0
    """Observations that ran since the last change."""
    accepted: tuple[DiagnosisOutcome, str, DiagnosisClaim] | None = None
    rejected_claims: int = 0

    def used_up(self) -> str:
        """Which limit leaves no more changes to try, or nothing."""
        if self.usage.rounds >= self.budget.max_rounds:
            return f"All {self.budget.max_rounds} rounds of changes were used."
        if self.laboratory.left("intervene") <= 0:
            return f"All {self.laboratory.budget.max_experiments} changes of the budget were tried."
        return ""

    # --- Tool calls ---

    async def _answer_all(self, calls: Sequence[ToolCall]) -> list[ToolReply]:
        """In order, except that all experiments of one reply run together, as one round."""
        replies: dict[int, ToolReply] = {}
        notes: dict[int, str] = {}
        round_: dict[int, Proposal] = {}
        for position, call in enumerate(calls):
            try:
                arguments, notes[position] = self._check_call(call)
                if call.name in ("test_change", "observe"):
                    round_[position] = self._proposal(call.name, arguments, list(round_.values()))
                    continue
                content, summary = getattr(self, f"_{call.name}")(arguments)
            except Refused as refusal:
                content, summary = self._refuse(call, refusal)
            replies[position] = ToolReply(call.id, content + notes.get(position, ""), summary)
        if round_:
            for position, content, summary in await self._experiment(round_):
                replies[position] = ToolReply(calls[position].id, content + notes[position], summary)
        return [replies[position] for position in range(len(calls))]

    def _fill_in(self, call: ToolCall, arguments: dict[str, Any], note: str) -> str:
        if not call.arguments or arguments.get("hypothesis_id"):
            return ""
        if call.name not in ("test_change", "observe", "abandon_hypothesis", "finish"):
            return ""
        if name := self._hypothesis_meant(call.arguments):
            arguments["hypothesis_id"] = name
            return f"\nThe hypothesis_id was missing. Your call refers only to {name}, so it was used."
        if call.name != "finish":
            known = ", ".join(self._open()) or "none so far"
            raise Refused(f"{call.name} needs hypothesis_id. Your hypotheses: {known}.{note}")
        arguments["hypothesis_id"] = ""
        return ""

    def _hypothesis_meant(self, arguments: Mapping[str, Any]) -> str:
        """The one hypothesis that a call without an id refers to in other words. Nothing if it names
        none or several: then only the model can say."""
        if arguments.get("conclusion") in ("no_diagnosis", "blocked"):
            return ""  # these are about no hypothesis
        tests = {result.experiment_id: proposal.hypothesis_id for proposal, result in self.laboratory.results}
        cited = arguments.get("evidence")
        named = [str(name) for name in cited] if isinstance(cited, list) else []
        if isinstance(earlier := arguments.get("builds_on"), str):
            named.append(earlier)
        meant = {tests[name] for name in named if name in tests}
        # Models like to add a description, such as "Test H1: a newer version".
        words = {
            word
            for key, value in arguments.items()
            if isinstance(value, str) and key not in ("command", "expect_contains", "expect_lacks")
            for word in re.findall(r"[\w-]+", value)
        }
        meant |= words & set(self.laboratory.statuses)
        return meant.pop() if len(meant) == 1 else ""

    def _open(self) -> list[str]:
        return [name for name in self.laboratory.statuses if name not in self.abandoned]

    # --- Hypotheses ---

    def _propose_hypotheses(self, arguments: dict[str, Any]) -> tuple[str, str]:
        proposed = arguments["hypotheses"]
        if not proposed:
            raise Refused("Give at least one hypothesis.")
        accepted, problems = [], []
        for one in proposed:
            try:
                if not isinstance(one, Mapping):
                    raise ValueError("each hypothesis needs id, statement and category")
                hypothesis = Hypothesis.model_validate(dict(one))
                self.laboratory.add_hypothesis(hypothesis)
            except (ValueError, ProposalError) as error:
                problems.append(reasons(error) if isinstance(error, ValueError) else str(error))
                continue
            accepted.append(hypothesis.id)
            self.news.append(f"proposed {hypothesis.id}")
            self.log(f"Agent: {hypothesis.id}: {hypothesis.statement}")
        if not accepted:
            raise Refused(" ".join(problems))
        text = f"Recorded: {', '.join(accepted)}."
        if problems:
            text += f" Not recorded: {'; '.join(problems)}."
        return f"{text} Now test them.", text

    def _abandon_hypothesis(self, arguments: dict[str, Any]) -> tuple[str, str]:
        name = self._known_hypothesis(arguments)
        self.abandoned.add(name)
        self.news.append(f"abandoned {name}")
        self.recorder.record("hypothesis_abandoned", hypothesis=name, reason=str(arguments["reason"]))
        self.log(f"Agent: gave up {name}. {arguments['reason']}")
        return f"{name} is abandoned.", f"{name} is abandoned."

    def _known_hypothesis(self, arguments: dict[str, Any]) -> str:
        name = str(arguments["hypothesis_id"])
        open_ones = self._open()
        if name in self.abandoned:
            raise Refused(f"You abandoned {name}. Open hypotheses: {', '.join(open_ones) or 'none'}.")
        if name not in open_ones:
            advice = (
                "Call propose_hypotheses first." if not open_ones else f"Yours are: {', '.join(open_ones)}."
            )
            raise Refused(f"There is no hypothesis {name!r}. {advice}")
        return name

    # --- Experiments ---

    def _proposal(self, tool: str, arguments: dict[str, Any], round_: Sequence[Proposal]) -> Proposal:
        """Refuses what can't work before it costs anything."""
        name = self._known_hypothesis(arguments)
        if len(self.laboratory.statuses) < MIN_HYPOTHESES:
            raise Refused("Propose at least one alternative explanation first, so that you can compare them.")
        earlier = self._changes_of(str(arguments["builds_on"])) if arguments.get("builds_on") else ()
        try:
            proposal = Proposal.model_validate(
                _as_proposal(tool, name, arguments, earlier, self.baseline.profile.languages)
            )
        except ValueError as error:
            text = re.sub(r"\b(?:action|expectation)\.(?:\w+\.)?", "", reasons(error))
            raise Refused(f"{text}.") from None
        if violations := self.laboratory.policy.check_proposal(proposal):
            raise Refused(violations[0].reason)
        if proposal.action.kind == "intervene":
            self._check_edits([change for change in proposal.action.changes if isinstance(change, Edit)])
        # What ran before runs only once, so it costs no round and no experiment.
        kind = proposal.action.kind
        new = {
            duplicate_key(one)
            for one in round_
            if one.action.kind == kind and not self.laboratory.runs_nothing_new(one)
        }
        if self.laboratory.runs_nothing_new(proposal) or duplicate_key(proposal) in new:
            return proposal
        if used_up := self.used_up():
            raise Refused(f"{used_up} Call finish now.")
        if kind == "intervene" and self.laboratory.left(kind) <= len(new):
            raise Refused("There are not that many changes left in the budget. Test the others first.")
        if kind == "observe":
            if self.laboratory.left(kind) <= len(new):
                most = self.laboratory.budget.max_observations
                raise Refused(
                    f"All {most} observations of the budget were used. You can still use test_change."
                )
            if self.looks + len(new) >= MAX_LOOKS:
                raise Refused(
                    f"You looked {MAX_LOOKS} times without testing a change. Use what you know: remove the "
                    "cause that you suspect with test_change. After that you can look again."
                )
        return proposal

    def _changes_of(self, name: str) -> tuple[Change, ...]:
        """All changes of an earlier experiment. Its container is gone: they are made again."""
        for proposal, result in self.laboratory.results:
            if result.experiment_id == name and isinstance(proposal.action, Intervene):
                return proposal.action.changes
        raise Refused(f"builds_on must name an earlier experiment made with test_change, not {name!r}.")

    async def _experiment(self, proposals: Mapping[int, Proposal]) -> list[tuple[int, str, str]]:
        runs = {duplicate_key(p): p for p in proposals.values() if not self.laboratory.runs_nothing_new(p)}
        changes = sum(one.action.kind == "intervene" for one in runs.values())
        self.usage.interventions += changes
        self.usage.observations += len(runs) - changes
        self.usage.repeated += len(proposals) - len(runs)
        self.looks = 0 if changes else self.looks + len(runs)
        new = changes > 0
        self.usage.rounds += new
        if new and self.usage.rounds > 1:
            # Only what can be seen: what came before, and what the agent did about it.
            self.recorder.record(
                "investigation_replanned",
                round=self.usage.rounds,
                after=self.last_round,
                hypotheses=self.news,
                testing=[proposal.hypothesis_id for proposal in proposals.values()],
            )
        if new:
            self.news = []
        self.log(f"Agent: {changes} changes and {len(runs) - changes} observations to run")
        results = await self.laboratory.run_round(list(proposals.values()))
        self._progress()
        seen = [f"{r.experiment_id}: {r.outcome}, prediction {r.prediction}" for r in results]
        self.last_round = seen if new else self.last_round + seen
        minutes = max(0, self.deadline - asyncio.get_running_loop().time()) / 60
        left = (
            f"Left: {self.budget.max_rounds - self.usage.rounds} rounds of changes, "
            f"{self.laboratory.left('observe')} observations, {minutes:.0f} minutes."
        )
        replies = []
        for (position, proposal), result in zip(proposals.items(), results, strict=True):
            status = self.laboratory.statuses[result.hypothesis_id]
            summary = (
                f"{result.experiment_id} for {result.hypothesis_id}: {result.outcome}, prediction "
                f"{result.prediction}. {result.hypothesis_id} is now {status}."
            )
            parts = [summary, result.reason, *self._advice(proposal, result), self._shown(result), left]
            if result.outcome == "different_failure" and result.fingerprint:
                failure = result.fingerprint.failures[0] if result.fingerprint.failures else None
                summary += f" New error: {failure.error_type}: {failure.message[:200]}" if failure else ""
            replies.append((position, "\n".join(parts), summary))
        return replies

    def _advice(self, proposal: Proposal, result: ExperimentResult) -> list[str]:
        """What follows from the result, and is easily missed."""
        if result.outcome == "different_failure" and result.fingerprint:
            return self._about_the_new_error(proposal, result)
        if result.prediction == "contradicted":
            return [
                f"Only this prediction failed. If {result.hypothesis_id} can hold in another form, test that."
            ]
        return []

    def _about_the_new_error(self, proposal: Proposal, result: ExperimentResult) -> list[str]:
        """Where it is, in the files as the change left them, and the two ways on from there."""
        name = result.duplicate_of or result.experiment_id
        failures = result.fingerprint.failures if result.fingerprint else ()
        changes = proposal.action.changes if isinstance(proposal.action, Intervene) else ()
        edits = [change for change in changes if isinstance(change, Edit)]
        parts = ["The original error no longer shows, but the command still fails. This is the new error:"]
        for failure in failures[:3]:
            where = f" at {failure.location.path}:{failure.location.line}" if failure.location else ""
            test = f"{failure.test}: " if failure.test else ""
            parts.append(f"  {test}{failure.error_type}: {failure.raw_message[:500]}{where}")
        place = next((failure.location for failure in failures if failure.location), None)
        if place:
            with contextlib.suppress(Refused):
                text = text_of(self.baseline.repo, place.path)
                for edit in edits:
                    if edit.path == place.path:
                        text = text.replace(edit.old, edit.new, 1)
                first, shown = around(text.split("\n"), place.line, 4, 3)
                parts.append(f"{place.path} with your change, from line {first}:")
                parts += [line[:MAX_LINE] for line in shown]
        if any(failure.error_type.startswith("AssertionError") for failure in failures[:3]):
            parts.append(
                "A check fails now, so the program gets further than before, but its result is not the "
                "expected one. If you can't see the value that it gives now, print it with observe and "
                f"builds_on {name}. Then correct your change."
            )
        parts += [
            "Decide which of these it is:",
            "- Your change removes the cause but does it in the wrong way: test a corrected version of it, "
            "without builds_on.",
            f"- Your change is right, and something else is wrong too: use builds_on {name}, with only what "
            "is still missing.",
        ]
        return parts

    def _shown(self, result: ExperimentResult) -> str:
        """The output of the last command that ran, which is the one that decided. Only as much of it as
        says something new: the rest can be read with read_output."""
        name = result.duplicate_of or result.experiment_id
        if result.duplicate_of:
            return f"Its output is that of {name}: read_output {name} shows it."
        if result.outcome == "original_failure" and result.comparison and result.comparison.result == "same":
            return f"The output shows the original failure again. read_output {name} shows it."
        limit = {"target_passes": 600, "different_failure": 1500}.get(result.outcome, 2000)
        for event in reversed(self.recorder.store.events(self.recorder.id)):
            execution = event.data.get("execution")
            if event.type == "command_finished" and event.data.get("experiment") == name:
                assert isinstance(execution, dict)
                output = self.recorder.store.output(self.recorder.id, str(execution["id"])) or ""
                heading = f"Output of {execution['id']} (exit code {execution['exit_code']}):"
                if result.fingerprint is None and result.outcome != "target_passes":
                    heading = f"{self._what_was_seen(result)}{heading}"
                return f"{heading}\n{self._shorten(output, str(execution['id']), limit)}"
        return "No command ran."

    def _what_was_seen(self, result: ExperimentResult) -> str:
        """An observation sees the original project, which is easily forgotten after a change."""
        proposal = next(p for p, r in self.laboratory.results if r.experiment_id == result.experiment_id)
        if not isinstance(proposal.action, Observe) or not self._changed_something():
            return ""
        if proposal.builds_on:
            return f"With the changes of {proposal.builds_on}. "
        return (
            "This is the original project, without any of your changes. To see it with them, use builds_on. "
        )

    # --- The end ---

    def _finish(self, arguments: dict[str, Any]) -> tuple[str, str]:
        try:
            if not arguments.get("hypothesis_id"):
                arguments.pop("hypothesis_id", None)
            claim = DiagnosisClaim.model_validate(arguments)
        except ValueError as error:
            raise Refused(f"{reasons(error)}.") from None
        if claim.conclusion == "diagnosis" and claim.hypothesis_id is None:
            raise Refused("With the conclusion diagnosis, hypothesis_id must name the hypothesis that holds.")
        open_ones = {name: self.laboratory.statuses[name] for name in self._open()}
        store = self.recorder.store
        outcome, reason = judge_claim(
            claim,
            open_ones,
            self.laboratory.results,
            lambda name: store.output(self.recorder.id, name),
        )
        used_up = self.used_up()
        untested = not used_up and not self._changed_something()
        if outcome in ("evidence_supported", "inconclusive") and untested:
            outcome = None
            reason = "No experiment has changed anything yet. Test a cause with test_change first."
        self.recorder.record("diagnosis_claimed", claim=claim, accepted=outcome is not None, reason=reason)
        if outcome is None:
            self.rejected_claims += 1
            if self.rejected_claims >= MAX_REJECTED_CLAIMS:
                why = f"The agent kept claiming what nothing showed. {reason}"
                if used_up:
                    raise Stopped("budget_exhausted", f"{used_up} {why}")
                raise Stopped("inconclusive", why)
            raise Refused(reason)
        if outcome == "inconclusive" and used_up:
            outcome, reason = "budget_exhausted", f"{used_up} {reason}"
        self.accepted = outcome, reason, claim
        self.ended = True
        return "Accepted.", "Accepted."

    def _first_message(self) -> str:
        """Enough to begin with. Everything else has to be asked for."""
        limits = [
            "",
            "YOUR LIMITS",
            f"{self.budget.max_rounds} rounds of changes, {self.laboratory.left('intervene')} changes in "
            f"all, {self.laboratory.left('observe')} observations, "
            f"{max(0, self.deadline - asyncio.get_running_loop().time()) / 60:.0f} minutes.",
        ]
        return "\n".join([*self._about_the_failure(), *self._about_the_project(), *limits])

    def _changed_something(self) -> bool:
        return any(proposal.action.kind == "intervene" for proposal, _ in self.laboratory.results)


_KINDS = {kind.model_fields["kind"].default: kind for kind in get_args(get_args(Change)[0])}


def _as_proposal(
    tool: str,
    hypothesis_id: str,
    arguments: dict[str, Any],
    earlier: Sequence[Change],
    languages: Sequence[str],
) -> dict[str, Any]:
    """The tools are flat, because small models fill in nested choices badly. The records are not."""
    if tool == "observe":
        if not {"expect_contains", "expect_lacks", "expect_exit_code"} & arguments.keys():
            raise ValueError(
                "observe also needs what you expect to see: expect_contains, expect_lacks or expect_exit_code"
            )
        expected = {
            "contains": arguments.get("expect_contains", ""),
            "lacks": arguments.get("expect_lacks", ""),
            "exit_code": arguments.get("expect_exit_code"),
        }
        action: dict[str, Any] = {
            "kind": "observe",
            "command": arguments["command"],
            "changes": [change.model_dump() for change in earlier],
        }
        return {
            "hypothesis_id": hypothesis_id,
            "builds_on": arguments["builds_on"] if earlier else None,
            "action": action,
            "expectation": {"kind": "output", **expected},
        }
    changes = []
    for change in arguments["changes"]:
        kind = change.get("kind") if isinstance(change, dict) else None
        if kind not in _KINDS:
            raise ValueError(f"each change needs a kind: {', '.join(_KINDS)}")
        # Fields of other kinds are left empty or filled with guesses, so only this kind's count.
        fields = _KINDS[kind].model_fields
        # Two things that can mean only one thing: an edit has no other name than that of its file,
        # and in a project with one language, a package is for that.
        if kind == "edit" and "path" not in change and "name" in change:
            change = {**change, "path": change["name"]}
        if "language" in fields and "language" not in change and len(languages) == 1:
            change = {**change, "language": languages[0]}
        if missing := [name for name, about in fields.items() if about.is_required() and name not in change]:
            raise ValueError(f"a change of kind {kind} also needs: {', '.join(missing)}")
        changes.append({name: change[name] for name in fields if name in change})
    if not changes:
        raise ValueError("changes is empty: say what to change")
    error = arguments.get("expect_error", "") if arguments["expect"] == "different_failure" else ""
    if earlier:
        # A later version or value of the same thing replaces the earlier one. Edits build on each other.
        named = {_what(change) for change in changes}
        kept = [change.model_dump() for change in earlier]
        changes = [
            change for change in kept if change["kind"] == "edit" or _what(change) not in named
        ] + changes
    return {
        "hypothesis_id": hypothesis_id,
        "builds_on": arguments["builds_on"] if earlier else None,
        "action": {"kind": "intervene", "changes": changes},
        "expectation": {"kind": "target", "result": arguments["expect"], "error": error},
    }


def _what(change: Mapping[str, Any]) -> tuple[Any, ...]:
    return change["kind"], change.get("language"), change.get("name")
