"""Shows an investigation in the terminal. Everything comes from the saved events."""

import json
import shlex
import textwrap
from collections.abc import Iterator
from pathlib import Path

from newcomer.investigate.schemas import (
    AgentUsage,
    Change,
    DiagnosisOutcome,
    Event,
    ExperimentState,
    FinalOutcome,
    HypothesisState,
    Investigation,
    Listed,
    Observe,
    Outcome,
    RepairEnd,
    RepairState,
    SuiteRun,
    Verdict,
    VerificationResult,
)
from newcomer.investigate.store import EventStore, read_investigation
from newcomer.redact import safe

HEADLINES: dict[Outcome, str] = {
    "reproduced": "Reproduced",
    "not_reproduced": "Not reproduced",
    "different_failure": "Another failure than expected",
    "setup_failed": "Setup failed",
    "unstable": "Unstable",
    "timed_out": "Timed out",
    "blocked": "Blocked",
    "inconclusive": "Inconclusive",
    "error": "Error",
    "cancelled": "Cancelled",
}
EXIT_CODES: dict[Outcome, int] = {
    "reproduced": 1,  # as in the plan: a failure without a verified repair
    "error": 2,
    "blocked": 4,
    "not_reproduced": 5,
    "different_failure": 5,
    "setup_failed": 5,
    "unstable": 5,
    "timed_out": 5,
    "inconclusive": 5,
    "cancelled": 130,
}
VERDICTS: dict[Verdict, tuple[str, int]] = {
    "verified": ("Repair verified", 0),
    "target_resolved": (
        "The failing command passes with this patch, but the patch may still be wrong: review it",
        3,
    ),
    "error": ("Verification failed to run", 2),
    "inconclusive": ("Repair not decided", 5),
    "rejected": ("Repair rejected", 1),
}
"""The headline and the exit code. With several repairs, the first in this order counts."""
DIAGNOSES: dict[DiagnosisOutcome, tuple[str, int]] = {
    # 1, as in the plan: the failure is still there, and no repair was verified.
    "intervention_validated": ("Cause found, and a change confirms it", 1),
    "evidence_supported": ("Likely cause found, but no change confirms it", 1),
    "inconclusive": ("Cause not found", 5),
    "budget_exhausted": ("Cause not found within the limits", 5),
    "blocked": ("Blocked", 4),
    "error": ("The investigation broke", 2),
    "cancelled": ("Cancelled", 130),
}
REPAIR_CODES: dict[RepairEnd, int] = {"cancelled": 130, "error": 2}
"""Without an accepted patch, if a model looked for one. Everything else is 1: the failure is still there."""
OLDER_RULE = (
    "Note: this was judged by an older rule. Its tests were compared only by number or by exit code, which "
    "today gives target resolved, not verified."
)
MAX_TESTS = 5
MAX_PATCH_LINES = 60


def exit_code(investigation: Investigation) -> int:
    assert investigation.conclusion
    if _no_repair(investigation):
        assert investigation.repair_outcome
        return REPAIR_CODES.get(investigation.repair_outcome.outcome, 1)
    if best := _best(investigation):
        return VERDICTS[best.verdict][1]
    if investigation.diagnosis and investigation.conclusion.outcome == "reproduced":
        return DIAGNOSES[investigation.diagnosis.outcome][1]
    return EXIT_CODES[investigation.conclusion.outcome]


def _no_repair(investigation: Investigation) -> bool:
    """A model looked for a repair, and none was accepted."""
    ended = investigation.repair_outcome
    return bool(ended and ended.outcome not in ("verified", "target_resolved", "not_started"))


def _best(investigation: Investigation) -> VerificationResult | None:
    if not investigation.conclusion or investigation.conclusion.outcome != "reproduced":
        return None
    results = [state.result for state in investigation.repairs if state.result]
    return min(results, key=lambda result: list(VERDICTS).index(result.verdict), default=None)


def final_outcome(investigation: Investigation) -> FinalOutcome:
    """What the headline, the exit code and the JSON all say."""
    conclusion, diagnosis = investigation.conclusion, investigation.diagnosis
    if not conclusion:
        return FinalOutcome(
            result="unfinished",
            verified=False,
            needs_review=False,
            headline="Not finished: it is still running, or it was killed.",
            reason="",
            exit_code=None,
        )
    result: str = conclusion.outcome
    headline, reason = HEADLINES[conclusion.outcome], conclusion.reason
    accepted = note = ""
    if diagnosis and conclusion.outcome == "reproduced":
        result, headline, reason = diagnosis.outcome, DIAGNOSES[diagnosis.outcome][0], diagnosis.reason
    if _no_repair(investigation):
        assert investigation.repair_outcome
        result, reason = investigation.repair_outcome.outcome, investigation.repair_outcome.reason
        headline = "Cause found, but no repair was verified"
    elif best := _best(investigation):
        which = f" ({best.candidate_id})" if len(investigation.repairs) > 1 else ""
        result, headline, reason = best.verdict, f"{VERDICTS[best.verdict][0]}{which}", best.reason
        accepted = best.candidate_id if best.verdict in ("verified", "target_resolved") else ""
        note = OLDER_RULE if best.verdict == "verified" and not _by_todays_rule(best) else ""
    return FinalOutcome(
        result=result,
        verified=result == "verified",
        needs_review=result == "target_resolved",
        headline=headline,
        reason=reason,
        exit_code=exit_code(investigation),
        candidate_id=accepted,
        note=note,
    )


def _by_todays_rule(result: VerificationResult) -> bool:
    """Whether tests were compared by name. What is saved stays as it was judged."""
    return all(
        "tests" == suite.before.level == suite.after.level
        for suite in result.suites
        if suite.result == "kept" or suite.before.level == "exit_code"
    )


def _in_part(investigation: Investigation) -> bool:
    """Whether the accepted repair has evidence that the rest still works, but not all of it."""
    best = _best(investigation)
    return bool(best and any(suite.result in ("kept", "unproven") for suite in best.suites))


def history(store: EventStore) -> list[Listed]:
    """All saved investigations, the newest first."""
    listed = []
    for name in store.ids():
        one = read_investigation(store, name)
        ended = final_outcome(one)
        listed.append(
            Listed(
                id=one.id,
                created_at=one.created_at,
                repo=one.repo,
                command=one.contract.command if one.contract else "",
                result=ended.result,
                verified=ended.verified,
            )
        )
    return listed


def render_history(listed: list[Listed]) -> str:
    if not listed:
        return "No investigations are saved here.\n"
    lines = [
        f"{one.id}  {one.result.replace('_', ' '):<24}{one.repo}: {textwrap.shorten(one.command, 60)}"
        for one in listed
    ]
    return "\n".join([*lines, ""])


def render_terminal(
    investigation: Investigation, width: int = 80, *, options: str = "", patches: Path | None = None
) -> str:
    """`patches` is the folder with the saved patches."""
    conclusion, diagnosis = investigation.conclusion, investigation.diagnosis
    ended = final_outcome(investigation)
    title = f"{ended.headline}. {ended.reason}" if ended.reason else ended.headline
    lines = ["", *textwrap.wrap(title, max(40, width - 1)), ""]
    if ended.note:
        lines += [*textwrap.wrap(ended.note, max(40, width - 1)), ""]
    if investigation.repair_outcome:
        lines += [*_stages(investigation, width), ""]

    def add(label: str, text: str, most: int = 4) -> None:
        room = max(30, width - 14)
        wrapped = textwrap.wrap(text, room, max_lines=most, placeholder=" [...]")
        for number, line in enumerate(wrapped or [""]):
            lines.append(f"  {label if number == 0 else '':<11}{line}".rstrip())

    if contract := investigation.contract:
        add("Command", contract.command)
        by = "" if "setup" in investigation.given else "  (from the project's files)"
        for number, command in enumerate(contract.setup):
            add("Setup" if number == 0 else "", command + (by if number == 0 else ""))
        if not contract.setup:
            add("Setup", "none" + by)
        if contract.expected_error:
            add("Expected", contract.expected_error)
    failed = next((run for run in investigation.runs if run.fingerprint), None)
    if failed and failed.fingerprint:
        failures = failed.fingerprint.failures
        for failure in failures[:MAX_TESTS]:
            if failure.test:
                add("Test", failure.test)
            error = f"{failure.error_type}: {failure.message}" if failure.error_type else failure.message
            add("Error", " ".join(error.split()))
            if failure.location:
                function = f", in {failure.location.function}" if failure.location.function else ""
                add("At", f"{failure.location.path}:{failure.location.line}{function}")
        if len(failures) > MAX_TESTS:
            add("", f"and {len(failures) - MAX_TESTS} more")
    for run in investigation.runs:
        text = run.status.replace("_", " ")
        if run.executions and run.executions[-1].exit_code is not None:
            text += f", exit code {run.executions[-1].exit_code}"
        add(f"Run {run.number}", text)
    environment = next((run.environment for run in investigation.runs if run.environment), None)
    if environment:
        versions = ", ".join(f"{name.capitalize()} {v}" for name, v in environment.runtimes.items())
        add("Ran on", ", ".join(part for part in (versions, environment.system) if part))
    if investigation.comparison:
        add("Compared", f"{investigation.comparison.result}. {investigation.comparison.reason}")
    for number, limit in enumerate(conclusion.limits if conclusion else ()):
        add("Limits" if number == 0 else "", limit)
    if investigation.experiments_note:
        add("Experiments", investigation.experiments_note)
    if diagnosis:
        lines.append("")
        if diagnosis.claim:
            add("Diagnosis", diagnosis.claim.explanation, most=12)
            add("", f"Written by the model. Based on: {', '.join(diagnosis.claim.evidence) or 'nothing'}")
        else:
            add("Diagnosis", "none")
        if usage := investigation.agent:
            add("Agent", _usage(usage))
    for state in investigation.hypotheses:
        hypothesis = state.hypothesis
        lines.append("")
        add(hypothesis.id, hypothesis.statement)
        add("", f"-> {state.status.replace('_', ' ')}. {state.reason or 'No experiment has decided it.'}")
        if state.abandoned:
            add("", f"given up: {state.abandoned}")
        for tried in investigation.experiments:
            if tried.experiment.proposal.hypothesis_id == hypothesis.id:
                add(f"  {tried.experiment.id}", _experiment(tried))
    if investigation.repairs_note:
        add("Repairs", f"Not verified. {investigation.repairs_note}")
    for repair in investigation.repairs:
        lines.append("")
        add(repair.candidate.id, repair.candidate.proposal.explanation)
        if source := _SOURCES[repair.candidate.source]:
            add("", f"{source} {repair.candidate.based_on}".strip())
        for label, text in _repair(repair, patches):
            if label == "Patch":
                lines.append(f"  {label:<11}{text}")  # in one piece, so that it can be copied
            else:
                add(label, text)
    if (usage := investigation.repairer) and usage.turns:
        lines.append("")
        add("Repairer", _usage(usage))
    lines += _patch_text(investigation, patches)
    if limits := _all_limits(investigation):
        lines.append("")
        for number, limit in enumerate(limits):
            add("Limits" if number == 0 else "", limit)
    lines += ["", f"  Everything recorded: newcomer investigate --show {investigation.id}{options}", ""]
    return "\n".join(lines)


def render_trace(store: EventStore, investigation: Investigation) -> str:
    """Every event in one line, and then the output of the failing command."""
    lines = ["Events", ""]
    for event in store.events(investigation.id):
        lines.append(f"{event.seq:>4}  {event.at:%H:%M:%S}  {event.type:<28}{_describe(event)}".rstrip())
    everything = [run.executions for run in investigation.runs]
    everything += [state.executions for state in investigation.experiments]
    everything += [state.executions for state in investigation.repairs]
    for executions in everything:
        for execution in executions[-1:]:
            output = store.output(investigation.id, execution.id) or ""
            shown = output.rstrip().split("\n")[-40:]
            first = max(1, len(output.rstrip().split("\n")) - 39)
            lines += ["", f"Output of {execution.id}: {execution.command}", ""]
            lines += [f"{first + number:>5}| {line}" for number, line in enumerate(shown)]
    return "\n".join([*lines, ""])


def _all_limits(investigation: Investigation) -> list[str]:
    results = [state.result for state in investigation.experiments if state.result]
    limits = [limit for result in results for limit in result.limits]
    limits += [limit for state in investigation.repairs if state.result for limit in state.result.limits]
    return list(dict.fromkeys(limits))


_SOURCES = {
    "given": "",
    "experiment": "The edits of an experiment, unchanged and without asking the model:",
    "model": "Written by the model, based on",
}


def _stages(investigation: Investigation, width: int) -> Iterator[str]:
    """How far it got. Each stage needs evidence of its own, so none stands for another."""
    ended, diagnosis = investigation.repair_outcome, investigation.diagnosis
    assert ended
    validated = [s.hypothesis.id for s in investigation.hypotheses if _was_validated(investigation, s)]
    which = f" ({', '.join(validated)})" if validated else ""
    proposed = len(investigation.repairs)
    resolved = ended.outcome in ("verified", "target_resolved")
    verified = ended.outcome == "verified"
    unknown = ""
    if resolved and not verified:
        partly = "shown only in part: see Before/now below"
        unknown = f" ({partly if _in_part(investigation) else 'nothing that passed before could show it'})"
    contract = investigation.contract
    checks = len(contract.acceptance) if contract else 0
    supported = bool(diagnosis and diagnosis.outcome in ("intervention_validated", "evidence_supported"))
    for reached, what in (
        (True, f"Failure reproduced in {len(investigation.runs)} new containers"),
        (supported, "Diagnosis supported by experiments"),
        (bool(validated), f"Cause confirmed by a change that removed the failure{which}"),
        (bool(proposed), f"Repairs proposed: {proposed}"),
        (resolved, "Failure gone in another new container, with the saved patch"),
        (verified, f"What worked before still works{unknown}"),
        (
            bool(resolved and checks),
            f"Your checks of the behavior pass: {checks}"
            if checks
            else "No checks of the behavior (--accept)",
        ),
    ):
        mark = f"  [{'x' if reached else ' '}] "
        yield from textwrap.wrap(what, max(40, width - 1), initial_indent=mark, subsequent_indent=" " * 6)


def _was_validated(investigation: Investigation, state: HypothesisState) -> bool:
    """Also if a repair has since given it another status."""
    return any(
        one.result and (one.result.outcome, one.result.prediction) == ("target_passes", "met")
        for one in investigation.experiments
        if one.experiment.proposal.hypothesis_id == state.hypothesis.id
    )


def _patch_text(investigation: Investigation, patches: Path | None) -> list[str]:
    """The accepted patch itself, so that it can be read before it is used."""
    ended = investigation.repair_outcome
    state = next((r for r in investigation.repairs if ended and r.candidate.id == ended.candidate_id), None)
    if not state or not state.patch or not patches or not (patches / state.patch.file).is_file():
        return []
    file = patches / state.patch.file
    shown = str(safe(file.read_text("utf-8", "replace"))).rstrip("\n").split("\n")
    more = [f"[... {len(shown) - MAX_PATCH_LINES} more lines]"] if len(shown) > MAX_PATCH_LINES else []
    text = [f"    {line}".rstrip() for line in [*shown[:MAX_PATCH_LINES], *more]]
    use = f"  Your files were not changed. After reading it: git apply {shlex.quote(str(file))}"
    warning = textwrap.wrap(_review(investigation), 74, initial_indent="  ", subsequent_indent="  ")
    return ["", *warning, "", "  The patch:", "", *text, "", use]


def _review(investigation: Investigation) -> str:
    """What the checks can't say about an accepted patch. Seen before the patch, not after it."""
    ended, contract = investigation.repair_outcome, investigation.contract
    checks = bool(contract and contract.acceptance)
    more = "" if checks else " To have the behavior that you expect checked as well, use --accept."
    if ended and ended.outcome == "target_resolved":
        shown = "only part of the evidence shows" if _in_part(investigation) else "nothing showed"
        return (
            f"NEEDS YOUR REVIEW. The failing command passes, but {shown} that the rest still works. "
            f"The patch may make the program do the wrong thing without an error.{more}"
        )
    return f"Please review it: tests can miss a mistake.{more}"


def _usage(usage: AgentUsage) -> str:
    rounds = f"{usage.rounds} rounds, " if usage.rounds else ""
    if usage.interventions or usage.observations:
        rounds = (
            f"{usage.interventions} changes in {usage.rounds} rounds, {usage.observations} observations, "
        )
    retries = f"{usage.retries} retries after server errors, " if usage.retries else ""
    return (
        f"{usage.model.get('model', 'unknown model')}: {usage.turns} replies, {rounds}"
        f"{retries}{usage.refused_calls} refused calls, {usage.input_tokens} tokens read and "
        f"{usage.output_tokens} written, {usage.model_seconds:.0f} of {usage.seconds:.0f} s in the model"
    )


def _repair(state: RepairState, patches: Path | None) -> Iterator[tuple[str, str]]:
    patch, result = state.patch, state.result
    if patch:
        yield "Changes", f"{', '.join(patch.files)} (lines added and removed: {patch.lines})"
        yield "Patch", str(patches / patch.file if patches else patch.file)
        if patch.seems_secret:
            yield "Warning", "The patch seems to contain a secret. It is saved unchanged: read it first."
    if not result:
        yield "", "-> unfinished"
        return
    yield "", f"-> {result.verdict.replace('_', ' ')}. {result.reason}"
    marks = {"passed": "ok", "failed": "FAILED", "unclear": "unclear", "unavailable": "not shown"}
    for check in result.checks:
        label = {"environment": "versions", "regression": "tests", "acceptance": "behavior"}.get(
            check.name, check.name
        )
        yield f"  {label}", f"{marks[check.result]}. {check.detail}"
    for suite in result.suites:
        yield "Before/now", f"{suite.command}: {_counts(suite.before)} -> {_counts(suite.after)}"
        for text in suite.regressions[:MAX_TESTS]:
            yield "", f"broken: {text}"
        if suite.still_failing:
            yield "", f"failed before too: {', '.join(suite.still_failing[:MAX_TESTS])}"
    if result.environment_differences:
        yield "Installed", "; ".join(result.environment_differences[:MAX_TESTS])


def _counts(suite: SuiteRun) -> str:
    if suite.level == "exit_code":
        return f"exit code {suite.exit_code}"
    names = {"passed": "passed", "failed": "failed", "skipped": "skipped", "could_not_run": "could not run"}
    counts = [f"{n} {names[k]}" for k, n in suite.counts.model_dump().items() if n]
    return ", ".join(counts) or "no tests"


def _experiment(state: ExperimentState) -> str:
    proposal, result = state.experiment.proposal, state.result
    if isinstance(proposal.action, Observe):
        after = f" with the changes of {proposal.builds_on}" if proposal.builds_on else ""
        what = f"look{after}: {proposal.action.command}"
    else:
        what = "; ".join(describe_change(change) for change in proposal.action.changes)
        if proposal.builds_on:
            what = f"{proposal.builds_on} and more: {what}"
    if not result:
        return f"{what} => unfinished"
    return f"{what} => {result.outcome.replace('_', ' ')}, prediction {result.prediction}. {result.reason}"


def describe_change(change: Change) -> str:
    match change.kind:
        case "edit":
            old, new = (textwrap.shorten(text, 60, placeholder=" [...]") for text in (change.old, change.new))
            return f"edit {change.path}: {old!r} -> {new!r}"
        case "variable":
            return f"set {change.name}={change.value}"
        case "package":
            return f"{change.name} {change.version}"
        case "runtime":
            return f"{change.language} {change.version}"


def _describe(event: Event) -> str:
    data = event.data
    run = f"run {data['run']}: " if "run" in data else ""
    if isinstance(name := data.get("experiment"), str):
        run = f"{name}: "
    if isinstance(name := data.get("repair"), str):
        run = f"{name}: "
    match event.type, data:
        case "repair_received", {"candidate": {"id": name, "proposal": {"explanation": explanation}}}:
            return f"{name}: {explanation}"
        case "policy_checked", {"violations": violations}:
            count = len(violations) if isinstance(violations, list) else 0
            return f"{run}{f'{count} violation(s)' if count else 'fine'}"
        case "patch_created", {"patch": {"file": file, "sha256": sha256}}:
            return f"{run}{file}, {str(sha256)[:12]}"
        case "patch_applied", {"sha256": sha256}:
            return f"{run}{str(sha256)[:12]}"
        case "target_checked" | "regression_checked" | "acceptance_checked", {
            "check": {"result": result, "detail": detail}
        }:
            return f"{run}{result}. {detail}"
        case "verification_finished", {"result": {"verdict": verdict, "seconds": seconds}}:
            return f"{run}{verdict}, {seconds} s"
        case "baseline_failed" | "repairs_stopped", {"reason": reason}:
            return str(reason)
        case "repair_started", {"hypothesis": of, "based_on": based_on, "reuses_edits": reuses}:
            how = "its edits are the patch" if reuses else "the model writes the patch"
            return f"{of}, {based_on or 'no experiment'}: {how}"
        case "repair_retried", {"after": after, "verdict": verdict}:
            return f"after {after}: {verdict}"
        case "repair_ended", {"repair_outcome": {"outcome": outcome, "reason": reason}}:
            return f"{outcome}. {reason}"
        case "model_requested", {"turn": turn}:
            return f"reply {turn}"
        case "model_retried", {"turn": turn, "retry": number, "most": most, "reason": reason}:
            return f"reply {turn}, retry {number} of {most}: {reason}"
        case "model_failed", {"turn": turn, "attempts": attempts, "reason": reason}:
            return f"reply {turn}, after {attempts} attempts: {reason}"
        case "model_replied", {"turn": turn, "calls": calls, "seconds": seconds}:
            names = [str(c["name"]) for c in calls if isinstance(c, dict)] if isinstance(calls, list) else []
            return f"reply {turn}: {', '.join(names) or 'no tool call'}, {seconds} s"
        case "file_inspected", {"path": path, "first_line": first, "last_line": last}:
            return f"{path}, lines {first} to {last}"
        case "output_inspected", {"output": output}:
            return str(output)
        case "files_searched", {"text": text, "matches": matches}:
            return f"{text!r}: {matches} matches"
        case "tool_call_refused", {"tool": tool, "reason": reason}:
            return f"{tool}: {reason}"
        case "hypothesis_abandoned", {"hypothesis": of, "reason": reason}:
            return f"{of}: {reason}"
        case "investigation_replanned", {"round": number, "after": after, "hypotheses": changed}:
            seen = "; ".join(map(str, after)) if isinstance(after, list) else ""
            new = f". Then {', '.join(map(str, changed))}" if isinstance(changed, list) and changed else ""
            return f"round {number}, after {seen}{new}"
        case "diagnosis_claimed", {"accepted": accepted, "reason": reason}:
            return f"{'accepted' if accepted else 'not accepted'}. {reason}"
        case "diagnosis_recorded", {"diagnosis": {"outcome": outcome}}:
            return str(outcome)
        case "experiment_scheduled", {"experiment": {"id": name, "proposal": {"hypothesis_id": of}}}:
            return f"{name}: for {of}"
        case "experiment_started", {"container": container, "queue_seconds": waited}:
            return f"{run}{container}, waited {waited} s"
        case "experiment_completed" | "experiment_cancelled", {
            "result": {"outcome": outcome, "timing": timing}
        }:
            seconds = timing["run_seconds"] if isinstance(timing, dict) else ""
            return f"{run}{outcome}, {seconds} s"
        case "hypothesis_proposed", {"hypothesis": {"id": of, "statement": statement}}:
            return f"{of}: {statement}"
        case "hypothesis_status_updated", {"hypothesis": of, "before": before, "status": status}:
            return f"{of}: {before} -> {status}"
        case "policy_violation", {"violation": {"reason": reason}}:
            return f"{run}{reason}"
        case "intervention_applied" | "experiments_stopped", _:
            return f"{run}{data.get('detail') or data.get('reason')}"
        case "observation_recorded", {"evidence": [{"summary": summary}, *_]}:
            return f"{run}{summary}"
        case "environment_prepared", {"image": image}:
            return str(image)
    inner = next(
        (data[k] for k in ("execution", "conclusion", "comparison", "fingerprint") if k in data), None
    )
    if isinstance(inner, dict):
        if event.type == "command_finished":
            code = "timed out" if inner["timed_out"] else f"exit {inner['exit_code']}"
            return f"{run}{inner['id']}: {code}, {inner['seconds']} s"
        if event.type == "failure_fingerprinted":
            failures = inner["failures"]
            return f"{run}{inner['kind']}, {len(failures) if isinstance(failures, list) else 0} failure(s)"
        return f"{run}{inner.get('outcome') or inner.get('result')}"
    keys = ("status", "command", "container", "repo", "sha256")
    return run + str(next((data[key] for key in keys if key in data), ""))


def to_json(store: EventStore, investigation: Investigation, patches: Path | None = None) -> str:
    """Everything, for other programs: the outcome, the records, the events, the patches as text, and all
    saved outputs. The patches are redacted here. The files themselves are not."""
    outputs = {
        name: store.output(investigation.id, name)
        for event in store.events(investigation.id)
        if event.type == "command_finished"
        and isinstance(execution := event.data["execution"], dict)
        and isinstance(name := execution["id"], str)
    }
    return json.dumps(
        {
            "schema_version": 1,
            "outcome": final_outcome(investigation).model_dump(mode="json"),
            "investigation": investigation.model_dump(mode="json"),
            "events": [event.model_dump(mode="json") for event in store.events(investigation.id)],
            "patches": {
                state.candidate.id: str(safe((patches / state.patch.file).read_text("utf-8", "replace")))
                for state in investigation.repairs
                if patches and state.patch and (patches / state.patch.file).is_file()
            },
            "outputs": outputs,
        },
        indent=2,
    )
