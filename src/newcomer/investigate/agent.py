"""The Diagnostic Agent: a model that investigates a reproduced failure.

The model chooses what to read, what to suspect and what to try. It never decides what an
experiment showed: the laboratory does, and judge_claim() decides what may be concluded.
"""

import asyncio
import contextlib
import json
import re
import sqlite3
import time
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from contextlib import AsyncExitStack
from dataclasses import dataclass, field, replace
from typing import Any, get_args

from newcomer.investigate.agent_prompts import DIAGNOSTIC_AGENT, TOOLS
from newcomer.investigate.commands import Recorder
from newcomer.investigate.evaluate import judge_claim
from newcomer.investigate.experiments import (
    MANIFESTS,
    Baseline,
    ExperimentsStopped,
    Laboratory,
    ProposalError,
    duplicate_key,
    open_laboratory,
)
from newcomer.investigate.schemas import (
    AgentBudget,
    AgentUsage,
    Change,
    Diagnosis,
    DiagnosisClaim,
    DiagnosisOutcome,
    Edit,
    Environment,
    ExperimentBudget,
    ExperimentResult,
    Hypothesis,
    Intervene,
    Proposal,
    Run,
    reasons,
)
from newcomer.models.types import ContextFullError, ModelError, Provider, ToolCall, ToolReply
from newcomer.repo.frozen import FrozenRepo
from newcomer.sandbox.slots import DEFAULT_SLOTS, open_slots
from newcomer.sandbox.types import SandboxLimits

MAX_FILE_BYTES = 1_000_000
MAX_SHOWN = 6000
"""Characters of a file or an output in one reply."""
MAX_SHOWN_AT_START = 3000
MAX_MATCHES = 30
MAX_LISTED = 120
MAX_BAD_TURNS = 4
MAX_SAME_CALL = 2
MAX_REJECTED_CLAIMS = 3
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
    started = time.monotonic()
    deadline = asyncio.get_running_loop().time() + budget.total_seconds
    usage = _Usage()
    laboratory: Laboratory | None = None
    agent: _Agent | None = None

    def record(outcome: DiagnosisOutcome, reason: str, claim: DiagnosisClaim | None = None) -> Diagnosis:
        diagnosis = Diagnosis(outcome=outcome, reason=reason, claim=claim)
        saved = AgentUsage(
            model=provider.settings,
            seconds=round(time.monotonic() - started, 1),
            model_seconds=round(usage.model_seconds, 1),
            **{name: getattr(usage, name) for name in _COUNTED},
        )
        recorder.record("diagnosis_recorded", diagnosis=diagnosis, usage=saved)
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
            agent = _Agent(provider, baseline, run, laboratory, recorder, agent_budget, deadline, usage, log)
            outcome, reason, claim = await agent.work()
    except asyncio.CancelledError:
        record("cancelled", f"It was stopped before it finished.{standing()}")
        raise
    except _Stopped as stop:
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


_COUNTED = (
    "turns", "rounds", "files_read", "refused_calls", "input_tokens", "output_tokens", "shortened",
)  # fmt: skip


@dataclass
class _Usage:
    turns: int = 0
    rounds: int = 0
    files_read: int = 0
    refused_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    shortened: int = 0
    model_seconds: float = 0


class _Stopped(Exception):
    def __init__(self, outcome: DiagnosisOutcome, reason: str) -> None:
        super().__init__(reason)
        self.outcome = outcome


class _Refused(Exception):
    """The call was not carried out. The text tells the model why, and what to do instead."""


@dataclass
class _Agent:
    provider: Provider
    baseline: Baseline
    run: Run
    laboratory: Laboratory
    recorder: Recorder
    budget: AgentBudget
    deadline: float
    usage: _Usage
    log: Callable[[str], None]
    calls: Counter[str] = field(default_factory=Counter)
    abandoned: set[str] = field(default_factory=set)
    news: list[str] = field(default_factory=list)
    """Hypotheses proposed or abandoned since the last round."""
    last_round: list[str] = field(default_factory=list)
    accepted: tuple[DiagnosisOutcome, str, DiagnosisClaim] | None = None
    rejected_claims: int = 0

    def used_up(self) -> str:
        """Which limit leaves no more experiments, or nothing."""
        if self.usage.rounds >= self.budget.max_rounds:
            return f"All {self.budget.max_rounds} rounds of experiments were used."
        if self.laboratory.experiments_left <= 0:
            return "All experiments of the budget were used."
        return ""

    async def work(self) -> tuple[DiagnosisOutcome, str, DiagnosisClaim]:
        conversation = self.provider.start(DIAGNOSTIC_AGENT, TOOLS)
        message: str | list[ToolReply] = self._first_message()
        bad_turns = 0
        while self.accepted is None:
            if self.usage.turns >= self.budget.max_turns:
                raise _Stopped(
                    "budget_exhausted", f"The {self.budget.max_turns} replies of the model were used."
                )
            self.usage.turns += 1
            turn_number = self.usage.turns
            sent = message if isinstance(message, str) else [reply.content for reply in message]
            self.recorder.record("model_requested", turn=turn_number, message=sent)
            started = time.monotonic()
            try:
                turn = await conversation.send(message)
            finally:
                seconds = time.monotonic() - started
                self.usage.model_seconds += seconds
            self.usage.input_tokens += turn.input_tokens
            self.usage.output_tokens += turn.output_tokens
            self.usage.shortened += turn.shortened
            self.recorder.record(
                "model_replied",
                turn=turn_number,
                text=turn.text,
                calls=[{"name": call.name, "arguments": call.arguments} for call in turn.tool_calls],
                stop=turn.stop,
                input_tokens=turn.input_tokens,
                output_tokens=turn.output_tokens,
                shortened=turn.shortened,
                seconds=round(seconds, 1),
            )
            if turn.stop == "refusal":
                raise _Stopped("error", "The model refused to continue.")
            if not turn.tool_calls:
                cut = "Your reply was cut off because it was too long. " if turn.stop == "length" else ""
                message = f"{cut}Continue with a tool call. If you are done, call finish."
                bad_turns += 1
            else:
                refused = self.usage.refused_calls
                message = await self._answer_all(turn.tool_calls)
                all_refused = self.usage.refused_calls - refused == len(turn.tool_calls)
                bad_turns = bad_turns + 1 if all_refused else 0
            if self.accepted is None and bad_turns >= MAX_BAD_TURNS:
                raise _Stopped(
                    "error", f"The model made no usable tool call in {bad_turns} replies in a row."
                )
        return self.accepted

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
            except _Refused as refusal:
                self.usage.refused_calls += 1
                self.recorder.record(
                    "tool_call_refused", tool=call.name, arguments=call.arguments, reason=str(refusal)
                )
                self.log(f"Agent: {call.name} refused. {refusal}")
                content, summary = f"Not done. {refusal}", f"{call.name} was refused."
            replies[position] = ToolReply(call.id, content + notes.get(position, ""), summary)
        if round_:
            for position, content, summary in await self._experiment(round_):
                replies[position] = ToolReply(calls[position].id, content + notes[position], summary)
        return [replies[position] for position in range(len(calls))]

    def _check_call(self, call: ToolCall) -> tuple[dict[str, Any], str]:
        """The arguments, and a note for the model about those that were ignored."""
        tool = next((tool for tool in TOOLS if tool.name == call.name), None)
        if tool is None:
            raise _Refused(
                f"There is no tool {call.name!r}. The tools are: {', '.join(t.name for t in TOOLS)}."
            )
        if self.accepted:
            raise _Refused("The investigation has ended.")
        if call.arguments is None:
            raise _Refused("The arguments are not valid JSON.")
        known = tool.parameters["properties"]
        arguments = {
            name: _unpacked(value, known[name]["type"])
            for name, value in call.arguments.items()
            if name in known
        }
        note = ""
        if ignored := [name for name in call.arguments if name not in known]:
            note = f"\nIgnored: {', '.join(ignored)}. {call.name} only has: {', '.join(known)}."
        if "hypothesis_id" in known and not arguments.get("hypothesis_id"):
            if name := self._hypothesis_meant(call.arguments):
                arguments["hypothesis_id"] = name
                note += f"\nThe hypothesis_id was missing. Your call refers only to {name}, so it was used."
            elif call.name != "finish":
                known_ones = ", ".join(self._open()) or "none so far"
                raise _Refused(f"{call.name} needs hypothesis_id. Your hypotheses: {known_ones}.{note}")
            else:
                arguments["hypothesis_id"] = ""
        if missing := [name for name in tool.parameters["required"] if name not in arguments]:
            raise _Refused(f"{call.name} also needs: {', '.join(missing)}.{note}")
        # Looking again is fine once, because old replies are shortened when the context fills up.
        key = json.dumps([call.name, arguments], sort_keys=True)
        self.calls[key] += 1
        if self.calls[key] > MAX_SAME_CALL:
            raise _Refused(
                "You made exactly this call before, and its result won't change. Try something else."
            )
        return arguments, note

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

    # --- Looking ---

    def _read_file(self, arguments: dict[str, Any]) -> tuple[str, str]:
        path = str(arguments["path"]).removeprefix("./")
        if {"node_modules", "site-packages"} & set(path.split("/")):
            raise _Refused("Installed packages aren't files of the project. Look at them with observe.")
        text = _text_of(self.baseline.repo, path)
        shown, first, last, total = _part(text, arguments.get("first_line", 1), MAX_SHOWN)
        self.usage.files_read += 1
        self.recorder.record("file_inspected", path=path, first_line=first, last_line=last, lines=total)
        self.log(f"Agent: read {path}, lines {first} to {last} of {total}")
        heading = f"{path}, lines {first} to {last} of {total}:"
        return f"{heading}\n{shown}", f"You read {path}, lines {first} to {last}. Read it again if needed."

    def _search_files(self, arguments: dict[str, Any]) -> tuple[str, str]:
        text = str(arguments["text"])
        if len(text) < 2:
            raise _Refused("Search for at least two characters.")
        found = []
        for file in self.baseline.repo.files:
            try:
                lines = _text_of(self.baseline.repo, file.path).split("\n")
            except _Refused:
                continue
            found += [
                f"{file.path}:{n}: {line.strip()[:200]}" for n, line in enumerate(lines, 1) if text in line
            ]
        self.recorder.record("files_searched", text=text, matches=len(found))
        self.log(f"Agent: searched for {text!r}, {len(found)} matches")
        more = f"\n({len(found) - MAX_MATCHES} more)" if len(found) > MAX_MATCHES else ""
        if more:
            self.usage.shortened += 1
        content = (
            "\n".join(found[:MAX_MATCHES]) + more if found else f"No file of the project contains {text!r}."
        )
        return content, f"You searched for {text!r}: {len(found)} matches."

    def _read_output(self, arguments: dict[str, Any]) -> tuple[str, str]:
        name = str(arguments["output_id"])
        text = self.recorder.store.output(self.recorder.id, name)
        if text is None:
            raise _Refused(f"There is no output {name!r}. Use an id that you saw, such as run1-target.")
        shown, first, last, total = _part(text, arguments.get("first_line", 1), MAX_SHOWN)
        self.recorder.record("output_inspected", output=name, first_line=first, last_line=last, lines=total)
        self.log(f"Agent: read output {name}, lines {first} to {last} of {total}")
        heading = f"{name}, lines {first} to {last} of {total}:"
        return f"{heading}\n{shown}", f"You read {name}, lines {first} to {last}."

    # --- Hypotheses ---

    def _propose_hypotheses(self, arguments: dict[str, Any]) -> tuple[str, str]:
        proposed = arguments["hypotheses"]
        if not proposed:
            raise _Refused("Give at least one hypothesis.")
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
            raise _Refused(" ".join(problems))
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
            raise _Refused(f"You abandoned {name}. Open hypotheses: {', '.join(open_ones) or 'none'}.")
        if name not in open_ones:
            advice = (
                "Call propose_hypotheses first." if not open_ones else f"Yours are: {', '.join(open_ones)}."
            )
            raise _Refused(f"There is no hypothesis {name!r}. {advice}")
        return name

    # --- Experiments ---

    def _proposal(self, tool: str, arguments: dict[str, Any], round_: Sequence[Proposal]) -> Proposal:
        """Refuses what can't work before it costs anything."""
        name = self._known_hypothesis(arguments)
        if len(self.laboratory.statuses) < MIN_HYPOTHESES:
            raise _Refused(
                "Propose at least one alternative explanation first, so that you can compare them."
            )
        earlier = self._changes_of(str(arguments["builds_on"])) if arguments.get("builds_on") else ()
        try:
            proposal = Proposal.model_validate(
                _as_proposal(tool, name, arguments, earlier, self.baseline.profile.languages)
            )
        except ValueError as error:
            text = re.sub(r"\b(?:action|expectation)\.(?:\w+\.)?", "", reasons(error))
            raise _Refused(f"{text}.") from None
        if violations := self.laboratory.policy.check_proposal(proposal):
            raise _Refused(violations[0].reason)
        if proposal.action.kind == "intervene":
            self._check_edits([change for change in proposal.action.changes if isinstance(change, Edit)])
        # What ran before runs only once, so it costs no round and no experiment.
        if not self.laboratory.runs_nothing_new(proposal):
            if used_up := self.used_up():
                raise _Refused(f"{used_up} Call finish now.")
            new = {duplicate_key(one) for one in round_ if not self.laboratory.runs_nothing_new(one)}
            if duplicate_key(proposal) not in new and self.laboratory.experiments_left <= len(new):
                raise _Refused("All experiments of the budget were used. Call finish now.")
        return proposal

    def _changes_of(self, name: str) -> tuple[Change, ...]:
        """All changes of an earlier experiment. Its container is gone: they are made again."""
        for proposal, result in self.laboratory.results:
            if result.experiment_id == name and isinstance(proposal.action, Intervene):
                return proposal.action.changes
        raise _Refused(f"builds_on must name an earlier experiment made with test_change, not {name!r}.")

    def _check_edits(self, edits: Sequence[Edit]) -> None:
        contents: dict[str, bytes] = {}
        for edit in edits:
            content = contents.get(edit.path, self.baseline.repo.read(edit.path))
            count = content.count(edit.old.encode())
            if count != 1:
                raise _Refused(
                    f"The text in old occurs {count} times in {edit.path}, and must occur exactly once. "
                    + (
                        "Copy it exactly from read_file, or use builds_on if an experiment put it there."
                        if not count
                        else "Include more of the text around it."
                    )
                )
            contents[edit.path] = content.replace(edit.old.encode(), edit.new.encode())

    async def _experiment(self, proposals: Mapping[int, Proposal]) -> list[tuple[int, str, str]]:
        new = any(not self.laboratory.runs_nothing_new(proposal) for proposal in proposals.values())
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
        self.log(f"Agent: round {self.usage.rounds}, {len(proposals)} experiments")
        results = await self.laboratory.run_round(list(proposals.values()))
        self.last_round = [f"{r.experiment_id}: {r.outcome}, prediction {r.prediction}" for r in results]
        minutes = max(0, self.deadline - asyncio.get_running_loop().time()) / 60
        left = (
            f"Left: {self.budget.max_rounds - self.usage.rounds} rounds, "
            f"{self.laboratory.experiments_left} experiments, {minutes:.0f} minutes."
        )
        replies = []
        for position, result in zip(proposals, results, strict=True):
            status = self.laboratory.statuses[result.hypothesis_id]
            summary = (
                f"{result.experiment_id} for {result.hypothesis_id}: {result.outcome}, prediction "
                f"{result.prediction}. {result.hypothesis_id} is now {status}."
            )
            parts = [summary, result.reason, *self._advice(result), self._shown(result), left]
            replies.append((position, "\n".join(parts), summary))
        return replies

    def _advice(self, result: ExperimentResult) -> list[str]:
        """What follows from the result, and is easily missed."""
        name = result.duplicate_of or result.experiment_id
        if result.outcome == "different_failure" and result.fingerprint:
            parts = [
                "The original error no longer shows. It may be repaired, or your change may have broken "
                "something before the program gets that far. This is the new error:"
            ]
            for failure in result.fingerprint.failures[:3]:
                where = f" at {failure.location.path}:{failure.location.line}" if failure.location else ""
                test = f"{failure.test}: " if failure.test else ""
                parts.append(f"  {test}{failure.error_type}: {failure.raw_message[:500]}{where}")
            parts.append(
                f"If the change was right but not enough, call test_change with builds_on {name} and only "
                "what is still missing."
            )
            return parts
        if result.prediction == "contradicted":
            return [
                f"Only this prediction failed. If {result.hypothesis_id} can hold in another form, test that."
            ]
        return []

    def _shown(self, result: ExperimentResult) -> str:
        """The output of the last command that ran, which is the one that decided."""
        name = result.duplicate_of or result.experiment_id
        for event in reversed(self.recorder.store.events(self.recorder.id)):
            execution = event.data.get("execution")
            if event.type == "command_finished" and event.data.get("experiment") == name:
                assert isinstance(execution, dict)
                output = self.recorder.store.output(self.recorder.id, str(execution["id"])) or ""
                heading = f"Output of {execution['id']} (exit code {execution['exit_code']}):"
                return f"{heading}\n{self._shorten(output, str(execution['id']))}"
        return "No command ran."

    def _shorten(self, text: str, name: str, limit: int = MAX_SHOWN_AT_START) -> str:
        """Keeps the start and more of the end, where errors usually are, and says what is missing."""
        text = text.strip("\n")
        if len(text) <= limit:
            return text or "(nothing)"
        self.usage.shortened += 1
        head, tail = text[: limit // 3], text[-(limit - limit // 3) :]
        head, tail = head.rpartition("\n")[0] or head, tail.partition("\n")[2] or tail
        missing = text.count("\n") + 1 - head.count("\n") - tail.count("\n") - 2
        first = head.count("\n") + 2
        return f"{head}\n[... {missing} lines left out. See read_output {name} from line {first} ...]\n{tail}"

    # --- The end ---

    def _finish(self, arguments: dict[str, Any]) -> tuple[str, str]:
        try:
            if not arguments.get("hypothesis_id"):
                arguments.pop("hypothesis_id", None)
            claim = DiagnosisClaim.model_validate(arguments)
        except ValueError as error:
            raise _Refused(f"{reasons(error)}.") from None
        if claim.conclusion == "diagnosis" and claim.hypothesis_id is None:
            raise _Refused(
                "With the conclusion diagnosis, hypothesis_id must name the hypothesis that holds."
            )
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
                    raise _Stopped("budget_exhausted", f"{used_up} {why}")
                raise _Stopped("inconclusive", why)
            raise _Refused(reason)
        if outcome == "inconclusive" and used_up:
            outcome, reason = "budget_exhausted", f"{used_up} {reason}"
        self.accepted = outcome, reason, claim
        return "Accepted.", "Accepted."

    def _changed_something(self) -> bool:
        return any(proposal.action.kind == "intervene" for proposal, _ in self.laboratory.results)

    # --- What it knows at the start ---

    def _first_message(self) -> str:
        """Enough to begin with. Everything else has to be asked for."""
        contract, profile, repo = self.baseline.contract, self.baseline.profile, self.baseline.repo
        parts = [
            "THE FAILURE",
            f"Failing command: {contract.command}",
            f"Folder: {contract.folder}",
            f"Setup that ran before it: {'; '.join(contract.setup) or 'none'}",
        ]
        if contract.expected_error:
            parts.append(f"Error that the user sees: {contract.expected_error}")
        found = self.baseline.original
        for failure in found.failures[:5]:
            where = f" at {failure.location.path}:{failure.location.line}" if failure.location else ""
            test = f"{failure.test}: " if failure.test else ""
            parts.append(f"Failure: {test}{failure.error_type}: {failure.raw_message[:1000]}{where}")
        if len(found.failures) > 5:
            parts.append(f"({len(found.failures) - 5} more failures are in the output)")
        output = self.recorder.store.output(self.recorder.id, found.execution_id) or ""
        parts += ["", f"OUTPUT ({found.execution_id}, exit code {found.exit_code})"]
        parts.append(self._shorten(output, found.execution_id, MAX_SHOWN))
        parts += self._code_around_the_failure()

        parts += ["", "THE PROJECT", f"Languages: {', '.join(profile.languages) or 'unknown'}"]
        if environment := self.run.environment:
            parts += _describe(environment)
        for finding in profile.findings:
            if finding.topic in ("runtime", "package_manager", "test_runner", "environment_variable"):
                value = " ".join(part for part in (finding.value, finding.note) if part)
                source = f" (from {finding.source})" if finding.source else ""
                parts.append(f"{finding.topic}: {finding.name} {value}{source}".rstrip())
        manifests = [
            file.path
            for file in repo.files
            if MANIFESTS.fullmatch(file.path.rpartition("/")[2]) and "lock" not in file.path
        ]
        for path in manifests[:3]:
            try:
                text = _text_of(repo, path)
            except _Refused:
                continue
            shown, _, last, total = _part(text, 1, MAX_SHOWN_AT_START)
            cut = f" (first {last} of {total} lines)" if last < total else ""
            parts += ["", f"{path}{cut}:", shown]
        paths = sorted(file.path for file in repo.files)
        parts += ["", f"FILES ({len(paths)})", "\n".join(paths[:MAX_LISTED])]
        if len(paths) > MAX_LISTED:
            self.usage.shortened += 1
            parts.append(f"({len(paths) - MAX_LISTED} more)")
        parts += [
            "",
            "YOUR LIMITS",
            f"{self.budget.max_rounds} rounds of experiments, "
            f"{self.laboratory.experiments_left} experiments, "
            f"{max(0, self.deadline - asyncio.get_running_loop().time()) / 60:.0f} minutes.",
        ]
        return "\n".join(parts)

    def _code_around_the_failure(self) -> list[str]:
        place = next((f.location for f in self.baseline.original.failures if f.location), None)
        if place is None:
            return []
        try:
            lines = _text_of(self.baseline.repo, place.path).split("\n")
        except _Refused:
            return []
        first = max(1, place.line - 8)
        shown = "\n".join(line[:300] for line in lines[first - 1 : place.line + 7])
        return ["", f"CODE AT THE FAILURE ({place.path}, from line {first})", shown]


def _describe(environment: Environment) -> list[str]:
    versions = ", ".join(f"{name} {version}" for name, version in environment.runtimes.items())
    parts = [f"Runs on: {versions}, {environment.system}"]
    for language, packages in environment.packages.items():
        listed = ", ".join(f"{name} {version}" for name, version in list(packages.items())[:60])
        parts.append(f"Installed {language} packages: {listed or 'none'}")
    return parts


def _unpacked(value: Any, kind: str) -> Any:
    """Models sometimes write a list or a number as text."""
    if isinstance(value, str) and kind in ("array", "integer"):
        with contextlib.suppress(ValueError):
            value = json.loads(value)
    expected = {"string": str, "integer": int, "array": list}[kind]
    if not isinstance(value, expected) or isinstance(value, bool):
        raise _Refused(f"{str(value)[:80]!r} should be of type {kind}.")
    return value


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
        expected = {
            "contains": arguments.get("expect_contains", ""),
            "lacks": arguments.get("expect_lacks", ""),
            "exit_code": arguments.get("expect_exit_code"),
        }
        action: dict[str, Any] = {"kind": "observe", "command": arguments["command"]}
        return {
            "hypothesis_id": hypothesis_id,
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


def _text_of(repo: FrozenRepo, path: str) -> str:
    """Only files that git tracks, from the frozen copy. Anything else simply isn't there."""
    try:
        content = repo.read(path)
    except KeyError:
        raise _Refused(f"There is no file {path!r} in the project. Paths are relative to its root.") from None
    if len(content) > MAX_FILE_BYTES or b"\0" in content[:8000]:
        raise _Refused(f"{path} is too large or not a text file. Use search_files or observe.")
    return content.decode("utf-8", "replace")


def _part(text: str, first: int, limit: int) -> tuple[str, int, int, int]:
    """Whole lines from `first` on, up to `limit` characters: text, first line, last line, total."""
    lines = text.removesuffix("\n").split("\n")
    first = min(max(1, first), len(lines))
    shown: list[str] = []
    size = 0
    for line in lines[first - 1 :]:
        size += len(line) + 1
        if shown and size > limit:
            break
        shown.append(line[:limit])
    return "\n".join(shown), first, first + len(shown) - 1, len(lines)
