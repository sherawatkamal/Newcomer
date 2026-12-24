"""Turns a finished run into a report: on the terminal, as Markdown and as JSON."""

import json
import re
import secrets
import textwrap
import time
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime
from importlib.metadata import version
from pathlib import Path
from typing import Any, TypeVar

from newcomer.agent.basis import Decision
from newcomer.agent.log import Claim, ReviewerAnswer, Step
from newcomer.agent.newcomer import AgentRun
from newcomer.agent.proof import Proof
from newcomer.agent.readme import ReadmeCommand
from newcomer.agent.reviewer import Review
from newcomer.agent.run import TestReport
from newcomer.agent.shell import normalize
from newcomer.agent.verdict import Result, Verdict, failing_step
from newcomer.errors import UserError
from newcomer.redact import safe

SCHEMA_VERSION = 1
REPORTS_DIR = Path.home() / ".newcomer" / "reports"
EXIT_CODES: dict[Result, int] = {
    "passed": 0,
    "stuck": 1,
    "passed with README gaps": 3,
    "blocked": 4,
    "inconclusive": 5,
}
"""2 is for errors, such as Docker not running."""

NOT_BLAMED = "The README is not being blamed for this."
MARKDOWN_TITLE = "# Newcomer report"

T = TypeVar("T")


@dataclass
class Summary:
    headline: str
    """The result in one plain sentence."""
    details: list[tuple[str, str]] = field(default_factory=list)
    """A label and a text, in order of importance. The label may be empty."""


# --- What to say ---


def summarize(report: TestReport) -> Summary:
    verdict = report.verdict
    at = _one_line(verdict.stuck_at)
    match verdict.result:
        case "passed":
            headline = "A new user can get this project running with only its README."
            details = [("How we know", _evidence(report))]
        case "passed with README gaps":
            headline = "A new user can get this project running, but the README leaves something out."
            details = [
                *(("README gap", gap) for gap in verdict.readme_problems),
                ("README should say", _suggestion(report)),
                ("How we know", _evidence(report)),
            ]
        case "stuck":
            headline = f"A new user gets stuck at: {at}" if at else "A new user gets stuck."
            details = [
                (_readme_line_label(report), at or "none"),
                ("Actual error", _actual_error(report)),
                ("Likely cause", verdict.reason),
                ("README should say", _suggestion(report)),
            ]
        case "blocked":
            headline = "This project needs something that the test can't provide, so the test stopped there."
            details = [
                (_readme_line_label(report), at or "none"),
                ("What is needed", verdict.reason),
                ("", NOT_BLAMED),
            ]
        case _:
            headline = "The test could not decide whether this README works."
            details = [
                ("", NOT_BLAMED),
                ("Why undecided", _why_undecided(report)),
                ("How far it got", _how_far(report)),
                ("What to do", "Run it again. If this keeps happening, try another model with --model."),
            ]
    details += [("Note", note) for note in report.notes]
    return Summary(headline, details)


def _evidence(report: TestReport) -> str:
    text = report.run.proof.evidence if report.run.proof else ""
    match = re.match(r"step (\d+): (.*)", text, re.DOTALL)
    if match is None:
        return "not recorded"
    step = next((step for step in report.run.steps if step.number == int(match[1])), None)
    if step and step.tool == "check_url":
        return f"Newcomer opened {step.input} itself, and the page answered (step {step.number})."
    return f'"{_one_line(match[2])}" worked and printed real output (step {match[1]}).'


def _actual_error(report: TestReport) -> str:
    failed = failing_step(report.run)
    if failed is None:
        return "None. Every command that ran worked, but the README doesn't say how to go on."
    review = report.review
    if review and review.log_step == failed.number and review.log_quote:
        return review.log_quote
    lines = [line.strip() for line in failed.output.splitlines() if line.strip()]
    telling = [
        line for line in lines if re.search(r"error|not found|no such|cannot|can't|failed", line, re.I)
    ]
    return (telling or lines or [f"No output ({failed.outcome})."])[-1]


def _suggestion(report: TestReport) -> str:
    if report.verdict.suggestions:
        return " ".join(report.verdict.suggestions)
    if report.review and report.review.readme_should_say:
        return f"{_without_fences(report.review.readme_should_say)} (a suggestion, not tested)"
    return "No suggestion was recorded."


def _without_fences(text: str) -> str:
    """Models like to answer with a code block. Shows its lines as `one`, then `two`."""

    def inline(match: re.Match[str]) -> str:
        lines = [line.strip() for line in match[1].splitlines() if line.strip()]
        return ", then ".join(f"`{line}`" for line in lines)

    return re.sub(r"```[\w-]*[ \t]*\n(.*?)(?:```|\Z)", inline, text, flags=re.DOTALL).strip()


def _why_undecided(report: TestReport) -> str:
    verdict, run = report.verdict, report.run
    if run.claim is None:
        return f"The agent stopped before it was done: {run.ended_because}."
    if report.review is None:
        tries = len(run.reviewer_answers)
        after = f" in {tries} tries" if tries else ""
        last = f" The last problem: {run.reviewer_answers[-1].rejected_because}" if tries else ""
        last = last or f" {report.review_error}"
        return f"The model that reviews the result gave no usable answer{after}.{last}"
    if verdict.agent_mistakes:
        return f"The agent made a mistake. {' '.join(verdict.agent_mistakes)}"
    if verdict.environment_problems:
        return f"Something went wrong with the test itself. {' '.join(verdict.environment_problems)}"
    return verdict.reason


def _how_far(report: TestReport) -> str:
    run = report.run
    if run.claim and run.claim.result == "passed" and run.proof and run.proof.evidence:
        return f"The project seemed to work. {_evidence(report)}"
    if failed := failing_step(run):
        return f'Step {failed.number} failed: "{_one_line(failed.input)}".'
    if run.steps:
        return f'Step {run.steps[-1].number}: "{_one_line(run.steps[-1].input)}".'
    return "It never ran a step."


def _readme_line_label(report: TestReport) -> str:
    wanted = normalize(report.verdict.stuck_at)
    for number, line in enumerate(report.readme.splitlines(), 1):
        if wanted and (
            normalize(line.strip().removeprefix("$ ")) == wanted or report.verdict.stuck_at in line
        ):
            return f"README line {number}"
    return "README line"


def cost(report: TestReport) -> str:
    if all(model.get("local") for model in report.models.values()):
        return "$0 (local)"
    return "unknown"


def _models(report: TestReport) -> str:
    names = list(dict.fromkeys(str(model.get("model")) for model in report.models.values()))
    return ", ".join(names) or "not recorded"


def _duration(seconds: float) -> str:
    whole = round(seconds)
    return f"{whole // 60} min {whole % 60} s" if whole >= 60 else f"{whole} s"


def _one_line(text: str, length: int = 200) -> str:
    text = " ".join(text.split())
    return text if len(text) <= length else f"{text[: length - 3]}..."


# --- Terminal ---

MAX_LINES = 24
_LABEL_WIDTH = 19


def render_terminal(report: TestReport, saved_at: str, width: int = 80) -> str:
    """Fits on one screen: long texts are cut here, and complete in the saved files."""
    width = max(50, min(width, 100))
    summary = summarize(report)
    head = textwrap.wrap(_one_line(summary.headline, 160), width)
    run = report.run
    foot = [
        "",
        *textwrap.wrap(
            f"Result: {report.verdict.result} (exit code {EXIT_CODES[report.verdict.result]})."
            f" {len(run.steps)} steps, {_duration(report.seconds)}.",
            width,
        ),
        *textwrap.wrap(
            f"Model: {_models(report)}. Tokens: {run.input_tokens:,} in, {run.output_tokens:,} out."
            f" Cost: {cost(report)}.",
            width,
        ),
        f"Full report: {saved_at}",  # never broken over lines, so that it can be copied
    ]
    room = MAX_LINES - len(head) - 1 - len(foot)
    for most in (4, 3, 2, 1):
        body = [line for label, text in summary.details for line in _labelled(label, text, width, most)]
        if len(body) <= room:
            break
    if len(body) > room:
        body = [*body[: room - 1], "(more in the full report)"]
    return "\n".join([*head, "", *body, *foot]) + "\n"


def _labelled(label: str, text: str, width: int, most: int) -> list[str]:
    if not label:
        return [*textwrap.wrap(text, width), ""]
    lines = textwrap.wrap(" ".join(text.split()), width - _LABEL_WIDTH) or [""]
    if len(lines) > most:
        lines = [
            *lines[: most - 1],
            textwrap.shorten(lines[most - 1], width - _LABEL_WIDTH - 4, placeholder="") + " ...",
        ]
    return [f"{label + ':' if index == 0 else '':<{_LABEL_WIDTH}}{line}" for index, line in enumerate(lines)]


# --- Markdown ---

_BASIS = {
    "exact": "README command",
    "interpreted": "README words",
    "prerequisite": "README requirement",
    "look": "looking around",
    "refused": "refused",
}
SHOWN_LINES = 20


def render_markdown(report: TestReport) -> str:
    summary, run = summarize(report), report.run
    parts = [
        MARKDOWN_TITLE + (f": {_prose(report.repo)}" if report.repo else ""),
        f"**{_prose(summary.headline)}**",
        "\n".join(
            (f"- **{_prose(label)}:** " if label else "- ")
            + (_code(text) if _is_literal(label) else _prose(text))
            for label, text in summary.details
        ),
        "| | |\n|---|---|\n"
        + "\n".join(
            f"| {name} | {_cell(value)} |"
            for name, value in (
                ("Result", f"{report.verdict.result} (exit code {EXIT_CODES[report.verdict.result]})"),
                ("Date", report.created_at or "not recorded"),
                ("Total time", _duration(report.seconds)),
                ("Model", _models(report)),
                ("Tokens", f"{run.input_tokens:,} in, {run.output_tokens:,} out"),
                ("Cost", cost(report)),
                ("Failure repeated in a new container", _repeated(report.replayed)),
            )
        ),
        "## Steps",
        "| Step | What | Why it was allowed | Result | Time |\n|---|---|---|---|---|\n"
        + "\n".join(
            f"| {step.number} | {_cell_code(step.input)} | {_BASIS[step.decision.kind]}"
            f" | {_cell(step.outcome)} | {step.seconds:.1f} s |"
            for step in run.steps
        )
        if run.steps
        else "No step was run.",
        "## Output of each step",
        *(_step_output(step) for step in run.steps),
    ]
    if run.reviewer_answers:
        parts += ["## Review", *(_answer(number, a) for number, a in enumerate(run.reviewer_answers, 1))]
    return "\n\n".join(parts) + "\n"


def _is_literal(label: str) -> bool:
    return label.startswith("README line") or label == "Actual error"


def _repeated(replayed: bool | None) -> str:
    return {True: "yes", False: "no", None: "not needed"}[replayed]


def _step_output(step: Step) -> str:
    title = f"**Step {step.number}:** {_code(_one_line(step.input))}"
    if step.refused:
        return f"{title}\n\nNot run. {_prose(step.decision.reason)}"
    lines = step.output.strip("\n").splitlines()
    if not lines:
        return f"{title}\n\nNo output."
    left_out = len(lines) - SHOWN_LINES
    if left_out > 0:
        title += f" (the last {SHOWN_LINES} of {len(lines)} lines)"
    text = "\n".join(_one_long_line(line) for line in lines[-SHOWN_LINES:])
    fence = "`" * max(3, 1 + max((len(run) for run in re.findall(r"`+", text)), default=0))
    return f"{title}\n\n{fence}text\n{text}\n{fence}"


def _one_long_line(line: str, length: int = 300) -> str:
    return line if len(line) <= length else f"{line[:length]} [... {len(line) - length} more characters]"


def _answer(number: int, answer: ReviewerAnswer) -> str:
    said = _prose(str((answer.answer or {}).get("problem") or answer.text or "no comment"))
    state = f"Rejected: {_prose(answer.rejected_because)}" if answer.rejected_because else "Accepted."
    return f"- Try {number}: {state} It said: {said}"


def _prose(text: str) -> str:
    """Text from a model or a project must not add links, images or HTML to the report."""
    pieces = re.split(r"(`[^`]+`)", " ".join(text.split()))
    return "".join(
        piece if index % 2 else re.sub(r"([\\*_\[\]|#])", r"\\\1", piece).replace("<", "&lt;")
        for index, piece in enumerate(pieces)
    )


def _code(text: str) -> str:
    text = " ".join(text.split())
    if not text:
        return "(nothing)"
    marks = "`" * (1 + max((len(run) for run in re.findall(r"`+", text)), default=0))
    space = " " if text.startswith("`") or text.endswith("`") else ""
    return f"{marks}{space}{text}{space}{marks}"


def _cell(text: str) -> str:
    return _prose(text)


def _cell_code(text: str) -> str:
    return _code(_one_line(text, 120)).replace("|", "\\|")


# --- JSON ---


def to_document(report: TestReport) -> dict[str, Any]:
    """Everything about a run, without control codes or secrets."""
    data = safe(asdict(report))
    summary = summarize(from_document(data))
    return {
        "schema_version": SCHEMA_VERSION,
        "newcomer_version": version("newcomer"),
        "result": report.verdict.result,
        "exit_code": EXIT_CODES[report.verdict.result],
        "headline": summary.headline,
        "summary": [{"label": label, "text": text} for label, text in summary.details],
        "tokens": {"input": report.run.input_tokens, "output": report.run.output_tokens},
        "cost": {
            "usd": 0 if cost(report) == "$0 (local)" else None,
            "text": cost(report),
        },
        **data,
    }


def from_document(data: dict[str, Any]) -> TestReport:
    run = dict(data["run"])
    run["steps"] = [_step(step) for step in run["steps"]]
    run["claim"] = _build(Claim, run["claim"]) if run.get("claim") else None
    run["proof"] = _build(Proof, run["proof"]) if run.get("proof") else None
    run["reviewer_answers"] = [_build(ReviewerAnswer, answer) for answer in run.get("reviewer_answers", [])]
    review = data.get("review")
    return _build(
        TestReport,
        {
            **data,
            "verdict": _build(Verdict, data["verdict"]),
            "run": _build(AgentRun, run),
            "review": _build(Review, {"log_line": 0, **review}) if review else None,
        },
    )


def _step(data: dict[str, Any]) -> Step:
    decision = dict(data["decision"])
    if command := decision.get("readme_command"):
        decision["readme_command"] = _build(ReadmeCommand, command)
    return _build(Step, {**data, "decision": _build(Decision, decision)})


def _build(kind: type[T], data: dict[str, Any]) -> T:
    """Ignores fields that this version doesn't know."""
    known = {field.name for field in fields(kind)}  # type: ignore[arg-type]
    return kind(**{name: value for name, value in data.items() if name in known})


def load_report(path: Path) -> TestReport:
    """Reads a saved log, also one from before logs had a schema version."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError as error:
        raise UserError(f"Can't read {path}: {error.strerror}") from None
    except ValueError:
        raise UserError(f"{path} is not a Newcomer log: it isn't valid JSON.") from None
    if not isinstance(data, dict) or not {"run", "verdict"} <= data.keys():
        raise UserError(f"{path} is not a Newcomer log.")
    schema = data.get("schema_version", 0)
    if not isinstance(schema, int) or schema > SCHEMA_VERSION:
        raise UserError(f"{path} was made by a newer version of Newcomer. Upgrade Newcomer to read it.")
    if schema == 0:
        data = _upgrade(data, path)
    try:
        report = from_document(safe(data))
        summarize(report)
        if report.verdict.result not in EXIT_CODES:
            raise ValueError
    except (KeyError, TypeError, ValueError, AttributeError):
        raise UserError(f"{path} is damaged, or not a Newcomer log.") from None
    return report


def _upgrade(data: dict[str, Any], path: Path) -> dict[str, Any]:
    """Fills in what older logs lack. At that time, only local models were supported."""
    models = data.get("models") or {"newcomer": {"model": "not recorded"}}
    stamp = re.search(r"(\d{8}-\d{6})", path.name)
    created = datetime.strptime(stamp[1], "%Y%m%d-%H%M%S").isoformat(" ") if stamp else ""
    name = path.name[: stamp.start()].strip("-") if stamp else ""
    return {
        **data,
        "models": {role: {**model, "local": True} for role, model in models.items()},
        "created_at": data.get("created_at") or created,
        "repo": data.get("repo") or name,
    }


# --- Files ---


def prepare_folder(folder: Path) -> Path:
    """Checked before a run, so that a wrong --out doesn't waste minutes."""
    try:
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        probe = folder / f".newcomer-{secrets.token_hex(4)}"
        probe.touch(mode=0o600, exist_ok=False)
        probe.unlink()
    except OSError as error:
        raise UserError(f"Can't save reports in {folder}: {error.strerror}") from None
    return folder


def save_report(report: TestReport, folder: Path = REPORTS_DIR) -> tuple[Path, TestReport]:
    """Writes the JSON log and the Markdown report. Returns the Markdown file, and what is safe to show."""
    document = to_document(report)
    shown = from_document(document)
    name = re.sub(r"[^\w.-]+", "-", shown.repo).strip(".-") or "repo"
    stem = f"{name}-{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(2)}"
    prepare_folder(folder)
    _write_new(folder / f"{stem}.json", json.dumps(document, indent=2) + "\n")
    markdown = folder / f"{stem}.md"
    _write_new(markdown, render_markdown(shown))
    return markdown, shown


def rebuild(log: Path, folder: Path) -> tuple[Path, TestReport]:
    """Writes the Markdown report of a saved log again. The log itself is never changed."""
    report = load_report(log)
    markdown = prepare_folder(folder) / f"{log.stem}.md"
    if markdown.is_symlink() or (markdown.exists() and not _is_our_report(markdown)):
        raise UserError(f"{markdown} exists and is not a Newcomer report. Choose another folder with --out.")
    markdown.unlink(missing_ok=True)
    _write_new(markdown, render_markdown(report))
    return markdown, report


def _is_our_report(path: Path) -> bool:
    return path.is_file() and path.read_bytes().startswith(MARKDOWN_TITLE.encode())


def _write_new(path: Path, text: str) -> None:
    """Only the user can read it: a project's output may be private."""
    path.touch(mode=0o600, exist_ok=False)
    path.write_text(text, encoding="utf-8")
