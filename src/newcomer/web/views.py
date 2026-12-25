"""What the pages show, taken from the saved events. Every status is decided here, not in the browser."""

from collections.abc import Sequence
from datetime import datetime
from typing import Any, Literal, get_args

from pydantic import BaseModel

from newcomer.investigate.repair import ACCEPTED
from newcomer.investigate.report import DIAGNOSES, HEADLINES, VERDICTS, final_outcome
from newcomer.investigate.report import _describe as describe
from newcomer.investigate.schemas import (
    DiagnosisOutcome,
    Event,
    HypothesisState,
    Investigation,
    Outcome,
    RepairState,
    VerificationResult,
)
from newcomer.investigate.store import EventStore, read_investigation
from newcomer.web.jobs import Jobs
from newcomer.web.requests import Mode

Status = Literal[
    "running", "unfinished",
    "verified", "target_resolved", "rejected",
    "cause_found", "likely_cause", "reproduced", "not_reproduced", "setup_failed",
    "inconclusive", "blocked", "budget_exhausted", "cancelled", "error", "unreadable",
]  # fmt: skip
"""verified needs regression evidence. target_resolved: the failing command passes, and nothing more is
known. These two are never mixed up."""

StageName = Literal["reproduce", "diagnose", "repair", "verify"]
StageState = Literal["done", "active", "waiting", "not_reached", "not_requested"]
MODES: tuple[Mode, ...] = get_args(Mode)
STAGES: tuple[StageName, ...] = ("reproduce", "diagnose", "repair", "verify")

_FROM_CONCLUSION: dict[Outcome, Status] = {
    "reproduced": "reproduced",
    "not_reproduced": "not_reproduced",
    "different_failure": "not_reproduced",
    "setup_failed": "setup_failed",
    "unstable": "inconclusive",
    "timed_out": "inconclusive",
    "blocked": "blocked",
    "inconclusive": "inconclusive",
    "error": "error",
    "cancelled": "cancelled",
}
_FROM_DIAGNOSIS: dict[DiagnosisOutcome, Status] = {
    "intervention_validated": "cause_found",
    "evidence_supported": "likely_cause",
    "inconclusive": "inconclusive",
    "budget_exhausted": "budget_exhausted",
    "blocked": "blocked",
    "error": "error",
    "cancelled": "cancelled",
}
_FROM_VERDICT: dict[str, Status] = {
    "verified": "verified",
    "target_resolved": "target_resolved",
    "verified_without_regression_tests": "target_resolved",  # its name until stage 5.2
    "rejected": "rejected",
    "inconclusive": "inconclusive",
    "error": "error",
}


class Result(BaseModel):
    status: Status
    headline: str
    reason: str
    note: str = ""
    """That an older rule judged it. The engine decides that; nothing is judged again."""


class AgentTokens(BaseModel):
    """Counted from the replies, so that it is also known while the agent still works."""

    agent: str
    turns: int = 0
    retries: int = 0
    """Requests that were sent again because the model server failed."""
    input_tokens: int = 0
    output_tokens: int = 0
    seconds: float = 0


class Summary(BaseModel):
    id: str
    created_at: datetime
    last_event_at: datetime
    repo: str
    command: str
    mode: Mode
    result: Result
    experiments: int
    repairs: int
    model: str
    tokens: int
    model_seconds: float


class Sandbox(BaseModel):
    """One container, for as long as the events say that it was used."""

    container: str
    label: str
    kind: Literal["run", "preparation", "control", "experiment", "baseline", "verification"]
    started_at: datetime
    ended_at: datetime | None


class RunningCommand(BaseModel):
    execution_id: str
    command: str
    since: datetime


class Stage(BaseModel):
    name: StageName
    state: StageState


class Detail(BaseModel):
    summary: Summary
    stages: tuple[Stage, ...]
    agents: tuple[AgentTokens, ...]
    sandboxes: tuple[Sandbox, ...]
    containers_at_once: int | None
    running_commands: tuple[RunningCommand, ...]
    accepted_repair: str | None
    """The candidate whose patch may be downloaded first. Read its verdict before using it."""
    last_seq: int
    investigation: Investigation


class EventLine(BaseModel):
    seq: int
    at: datetime
    type: str
    text: str


def event_line(event: Event) -> EventLine:
    return EventLine(seq=event.seq, at=event.at, type=event.type, text=describe(event))


# --- The result ---


def _verdict_result(result: VerificationResult) -> Result:
    return Result(
        status=_FROM_VERDICT[result.verdict], headline=VERDICTS[result.verdict][0], reason=result.reason
    )


def accepted_repair(found: Investigation) -> RepairState | None:
    """The best patch that the verifier accepted. The model's word plays no part."""
    accepted = [one for one in found.repairs if one.result and one.result.verdict in ACCEPTED]
    return min(
        accepted, key=lambda one: ACCEPTED.index(one.result.verdict) if one.result else 0, default=None
    )


def _without_false_claims(found: Investigation, state: HypothesisState) -> HypothesisState:
    """Before target_resolved existed, a repair that only got that far was saved as repair_verified."""
    verified = any(
        one.result and one.result.verdict == "verified"
        for one in found.repairs
        if one.candidate.proposal.hypothesis_id == state.hypothesis.id
    )
    if state.status != "repair_verified" or verified:
        return state
    return state.model_copy(update={"status": "target_resolved"})


_MEANS_VERIFIED = "Verified means that the patch meets this contract. It "


def _with_fitting_limits(state: RepairState) -> RepairState:
    """The engine explains "verified" with every repair. Without that verdict it would look like one."""
    if not state.result or state.result.verdict == "verified":
        return state
    limits = tuple(
        f"This result {text.removeprefix(_MEANS_VERIFIED)}" if text.startswith(_MEANS_VERIFIED) else text
        for text in state.result.limits
    )
    return state.model_copy(update={"result": state.result.model_copy(update={"limits": limits})})


def result_of(found: Investigation, *, running: bool = False) -> Result:
    conclusion = found.conclusion
    if conclusion is None:
        if running:
            return Result(status="running", headline="Running", reason="")
        reason = "It has no result. It is running in another Newcomer, or it was killed."
        return Result(status="unfinished", headline="Not finished", reason=reason)
    if conclusion.outcome != "reproduced":
        status = _FROM_CONCLUSION[conclusion.outcome]
        return Result(status=status, headline=HEADLINES[conclusion.outcome], reason=conclusion.reason)

    results = [state.result for state in found.repairs if state.result]
    if accepted := accepted_repair(found):
        assert accepted.result
        return _verdict_result(accepted.result)
    ended = found.repair_outcome
    if ended and ended.outcome != "not_started":
        rejected = any(result.verdict == "rejected" for result in results)
        # An accepted outcome without the verifier's result would be a contradiction. Never show it as one.
        ends: dict[str, tuple[Status, str]] = {
            "not_repaired": (
                "rejected" if rejected else "inconclusive",
                "Cause found, but no repair was accepted",
            ),
            "budget_exhausted": ("budget_exhausted", "Cause found, but no repair within the limits"),
            "cancelled": ("cancelled", "Cancelled"),
            "error": ("error", "The repair broke"),
        }
        status, headline = ends.get(ended.outcome, ("inconclusive", "Repair not decided"))
        return Result(status=status, headline=headline, reason=ended.reason)
    if results:
        order = list(VERDICTS)
        return _verdict_result(min(results, key=lambda result: order.index(result.verdict)))
    if diagnosis := found.diagnosis:
        status, headline = _FROM_DIAGNOSIS[diagnosis.outcome], DIAGNOSES[diagnosis.outcome][0]
        return Result(status=status, headline=headline, reason=diagnosis.reason)
    return Result(status="reproduced", headline=HEADLINES["reproduced"], reason=conclusion.reason)


# --- How far it got ---


def _mode(events: Sequence[Event]) -> Mode:
    """What was asked for. Older records don't have it, so for them this is what was reached."""
    if (asked := events[0].data.get("mode") if events else None) in MODES:
        return asked
    kinds = {event.type for event in events}
    if kinds & {"repair_started", "repair_ended", "repair_received"}:
        return "repair"
    if kinds & {"agent_started", "diagnosis_recorded", "hypothesis_proposed"}:
        return "diagnose"
    return "reproduce"


def stages(events: Sequence[Event], mode: Mode, *, running: bool) -> tuple[Stage, ...]:
    reached: list[StageName] = ["reproduce"]
    current: StageName = "reproduce"
    for event in events:
        if event.type in ("agent_started", "hypothesis_proposed", "preparation_started"):
            current = "diagnose"
        elif event.type in ("repair_started", "repair_received", "repair_retried"):
            current = "repair"
        elif event.type in ("baseline_started", "verification_started"):
            current = "verify"
        if current not in reached:
            reached.append(current)
    wanted = {"reproduce": 1, "diagnose": 2, "repair": 4}[mode]

    def state(name: StageName) -> StageState:
        if running and name == current:
            return "active"
        if name in reached:
            return "done"
        if STAGES.index(name) >= wanted:
            return "not_requested"
        return "waiting" if running else "not_reached"

    return tuple(Stage(name=name, state=state(name)) for name in STAGES)


# --- What ran where ---


def _owner(event: Event, name: str) -> str:
    return str(event.data.get(name, ""))


def sandboxes(events: Sequence[Event]) -> tuple[Sandbox, ...]:
    found: dict[str, Sandbox] = {}

    def begin(event: Event, key: str, label: str, kind: Any) -> None:
        container = str(event.data.get("container", ""))
        found[key] = Sandbox(container=container, label=label, kind=kind, started_at=event.at, ended_at=None)

    def end(event: Event, *keys: str) -> None:
        for key in keys:
            if (one := found.get(key)) and one.ended_at is None:
                found[key] = one.model_copy(update={"ended_at": event.at})

    for event in events:
        run, tried, repair = (_owner(event, name) for name in ("run", "experiment", "repair"))
        match event.type:
            case "run_started":
                begin(event, f"run{run}", f"Run {run}", "run")
            case "run_finished":
                end(event, f"run{run}")
            case "preparation_started":
                begin(event, "preparation", "Prepare", "preparation")
            case "environment_prepared":
                end(event, "preparation")
            case "control_started":
                begin(event, "control", "Control", "control")
            case "control_finished":
                end(event, "control")
            case "experiment_started":
                begin(event, tried, tried, "experiment")
            case "experiment_completed" | "experiment_cancelled":
                end(event, tried)
            case "baseline_started":
                begin(event, "baseline", "Baseline", "baseline")
            case "baseline_recorded" | "baseline_failed":
                end(event, "baseline")
            case "verification_started":
                begin(event, repair, repair, "verification")
            case "verification_finished":
                end(event, repair)
            case "experiments_stopped" | "diagnosis_recorded":
                end(event, "preparation", "control")
            case "finished":
                end(event, *found)
    return tuple(found.values())


def running_commands(events: Sequence[Event]) -> tuple[RunningCommand, ...]:
    open_ones: dict[str, RunningCommand] = {}
    for event in events:
        if event.type == "command_started":
            name = str(event.data["execution_id"])
            open_ones[name] = RunningCommand(
                execution_id=name, command=str(event.data["command"]), since=event.at
            )
        elif event.type == "command_finished" and isinstance(done := event.data["execution"], dict):
            open_ones.pop(str(done["id"]), None)
        elif event.type in ("run_finished", "experiment_completed", "experiment_cancelled",
                            "verification_finished", "baseline_failed", "finished"):  # fmt: skip
            # A command that was stopped with its container has no end of its own.
            owner = f"run{event.data['run']}" if "run" in event.data else ""
            owner = owner or _owner(event, "experiment") or _owner(event, "repair")
            for name in [n for n in open_ones if event.type == "finished" or n.startswith(f"{owner}-")]:
                del open_ones[name]
    return tuple(open_ones.values())


def tokens(events: Sequence[Event]) -> tuple[AgentTokens, ...]:
    found: dict[str, AgentTokens] = {}
    for event in events:
        if event.type not in ("model_replied", "model_retried"):
            continue
        data: dict[str, Any] = dict(event.data)
        name = data.get("agent", "Agent")  # before there was a Repairer, it had no name
        before = found.get(name) or AgentTokens(agent=name)
        if event.type == "model_retried":
            found[name] = before.model_copy(update={"retries": before.retries + 1})
        else:
            found[name] = AgentTokens(
                agent=before.agent,
                turns=before.turns + 1,
                retries=before.retries,
                input_tokens=before.input_tokens + data["input_tokens"],
                output_tokens=before.output_tokens + data["output_tokens"],
                seconds=round(before.seconds + data["seconds"], 1),
            )
    return tuple(found.values())


# --- Reading ---


class Reader:
    """Reads what the engine saved, whichever Newcomer saved it."""

    def __init__(self, store: EventStore, jobs: Jobs) -> None:
        self.store, self.jobs = store, jobs
        self._finished: dict[str, Summary] = {}
        """A finished investigation never changes, so it is put together only once."""

    def exists(self, investigation_id: str) -> bool:
        first = self.store.events(investigation_id)[:1]
        return bool(first) and first[0].type == "investigation_started"

    def ended(self, investigation_id: str, after: int) -> bool:
        """Whether its last event is a number that was already sent, as after a reconnect."""
        last = self.store.events(investigation_id, after - 1)
        return bool(last) and last[-1].type == "finished"

    def summaries(self) -> list[Summary]:
        return [self._summary(name) for name in self.store.ids()]

    def _summary(self, name: str) -> Summary:
        if known := self._finished.get(name):
            return known
        events = self.store.events(name)
        try:
            summary = self._summarize(read_investigation(self.store, name), events)
        except Exception as error:  # one broken record must not hide all others
            return _unreadable(name, events, error)
        if events[-1].type == "finished":
            self._finished[name] = summary
        return summary

    def _summarize(self, found: Investigation, events: Sequence[Event]) -> Summary:
        asked = self.jobs.mode_of(found.id)
        result = result_of(found, running=asked is not None)
        used = tokens(events)
        return Summary(
            id=found.id,
            created_at=found.created_at,
            last_event_at=events[-1].at,
            repo=found.repo,
            command=found.contract.command if found.contract else "",
            mode=asked or _mode(events),
            result=result.model_copy(update={"note": final_outcome(found).note}),
            experiments=len(found.experiments),
            repairs=len(found.repairs),
            model=_model(events),
            tokens=sum(one.input_tokens + one.output_tokens for one in used),
            model_seconds=round(sum(one.seconds for one in used), 1),
        )

    def detail(self, name: str) -> Detail:
        events = self.store.events(name)
        found = read_investigation(self.store, name)
        summary = self._summarize(found, events)
        running = summary.result.status == "running"
        at_once = events[0].data.get("containers_at_once")
        accepted = accepted_repair(found)
        hypotheses = tuple(_without_false_claims(found, state) for state in found.hypotheses)
        repairs = tuple(_with_fitting_limits(state) for state in found.repairs)
        return Detail(
            summary=summary,
            stages=stages(events, summary.mode, running=running),
            agents=tokens(events),
            sandboxes=sandboxes(events),
            containers_at_once=at_once if isinstance(at_once, int) else None,
            running_commands=running_commands(events) if running else (),
            accepted_repair=accepted.candidate.id if accepted else None,
            last_seq=events[-1].seq,
            investigation=found.model_copy(update={"hypotheses": hypotheses, "repairs": repairs}),
        )


def _model(events: Sequence[Event]) -> str:
    for event in events:
        if event.type in ("agent_started", "repair_started") and isinstance(
            model := event.data.get("model"), dict
        ):
            return str(model.get("model", ""))
    return ""


def _unreadable(name: str, events: Sequence[Event], error: Exception) -> Summary:
    reason = f"This version of Newcomer can't read it ({type(error).__name__})."
    return Summary(
        id=name,
        created_at=events[0].at,
        last_event_at=events[-1].at,
        repo=str(events[0].data.get("repo", "")),
        command="",
        mode="reproduce",
        result=Result(status="unreadable", headline="Unreadable", reason=reason),
        experiments=0,
        repairs=0,
        model="",
        tokens=0,
        model_seconds=0,
    )
