"""Shows an investigation in the terminal. Everything comes from the saved events."""

import json
import textwrap

from newcomer.investigate.schemas import Change, Event, ExperimentState, Investigation, Observe, Outcome
from newcomer.investigate.store import EventStore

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
MAX_TESTS = 5


def render_terminal(investigation: Investigation, width: int = 80, *, options: str = "") -> str:
    conclusion = investigation.conclusion
    title = "Not finished: it is still running, or it was killed."
    if conclusion:
        title = f"{HEADLINES[conclusion.outcome]}. {conclusion.reason}"
    lines = ["", *textwrap.wrap(title, max(40, width - 1)), ""]

    def add(label: str, text: str) -> None:
        room = max(30, width - 14)
        for number, line in enumerate(textwrap.wrap(text, room, max_lines=4, placeholder=" [...]") or [""]):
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
    for state in investigation.hypotheses:
        hypothesis = state.hypothesis
        lines.append("")
        add(hypothesis.id, hypothesis.statement)
        add("", f"-> {state.status.replace('_', ' ')}. {state.reason or 'No experiment has decided it.'}")
        for tried in investigation.experiments:
            if tried.experiment.proposal.hypothesis_id == hypothesis.id:
                add(f"  {tried.experiment.id}", _experiment(tried))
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
        lines.append(f"{event.seq:>4}  {event.at:%H:%M:%S}  {event.type:<26}{_describe(event)}".rstrip())
    everything = [run.executions for run in investigation.runs]
    everything += [state.executions for state in investigation.experiments]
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
    return list(dict.fromkeys(limit for result in results for limit in result.limits))


def _experiment(state: ExperimentState) -> str:
    proposal, result = state.experiment.proposal, state.result
    if isinstance(proposal.action, Observe):
        what = f"look: {proposal.action.command}"
    else:
        what = "; ".join(describe_change(change) for change in proposal.action.changes)
    if not result:
        return f"{what} => unfinished"
    return f"{what} => {result.outcome.replace('_', ' ')}, prediction {result.prediction}. {result.reason}"


def describe_change(change: Change) -> str:
    match change.kind:
        case "edit":
            return f"edit {change.path}"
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
    match event.type, data:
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


def to_json(store: EventStore, investigation: Investigation) -> str:
    """Everything, for other programs: the records, the events, and all saved outputs."""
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
            "investigation": investigation.model_dump(mode="json"),
            "events": [event.model_dump(mode="json") for event in store.events(investigation.id)],
            "outputs": outputs,
        },
        indent=2,
    )
