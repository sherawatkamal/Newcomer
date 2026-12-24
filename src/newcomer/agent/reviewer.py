"""The Reviewer: one model call that sees only the README and the log."""

from dataclasses import dataclass, replace

from newcomer.agent.log import ReviewerAnswer, Step
from newcomer.agent.newcomer import AgentRun, invalid_arguments
from newcomer.agent.prompts import REVIEW_TOOL, REVIEWER
from newcomer.agent.readme import Readme
from newcomer.models.types import ModelError, Provider, ToolReply
from newcomer.terminal import clean

MAX_ATTEMPTS = 3
OUTPUT_START, OUTPUT_END, LINE_LENGTH = 400, 1200, 400


@dataclass(frozen=True)
class Review:
    project_worked: bool
    cause: str
    readme_quote: str
    log_step: int
    log_line: int
    unsupported_steps: list[int]
    problem: str
    readme_should_say: str = ""
    log_quote: str = ""
    """The whole line, copied from the log by our own code."""


async def review_run(readme: Readme, run: AgentRun, findings: list[str], provider: Provider) -> Review:
    """`findings` are facts established by our own code. Raises ModelError if there is no valid review."""
    conversation = provider.start(REVIEWER, [REVIEW_TOOL])
    message: str | list[ToolReply] = _describe(readme, run, findings)
    problem = ""
    for _ in range(MAX_ATTEMPTS):
        turn = await conversation.send(message)
        run.input_tokens += turn.input_tokens
        run.output_tokens += turn.output_tokens
        if not turn.tool_calls:
            problem = "submit_review was not called."
            run.reviewer_answers.append(ReviewerAnswer(None, turn.text, problem))
            message = f"Not accepted: {problem} Call it now."
            continue
        call = turn.tool_calls[0]
        invalid = invalid_arguments(call.arguments, REVIEW_TOOL.parameters)
        if invalid is None and call.arguments is not None:
            review = Review(**{name: call.arguments[name] for name in REVIEW_TOOL.parameters["properties"]})
            text, invalid = _find_line(review.log_step, review.log_line, run.steps)
            if readme.find(review.readme_quote) is None:
                invalid = "readme_quote is not in the README. Copy the words exactly."
            if not invalid:
                run.reviewer_answers.append(ReviewerAnswer(call.arguments, turn.text, ""))
                return replace(review, log_quote=text)
        problem = invalid or ""
        run.reviewer_answers.append(ReviewerAnswer(call.arguments, turn.text, problem))
        message = [
            ToolReply(other.id, f"Not accepted: {problem} Try again.", "invalid") for other in turn.tool_calls
        ]
    raise ModelError(f"the Reviewer gave no valid review: {problem}")


def _find_line(step_number: int, line_number: int, steps: list[Step]) -> tuple[str, str]:
    """The text of a line the Reviewer pointed at, or why there is none."""
    step = next((step for step in steps if step.number == step_number), None)
    if step is None:
        return "", f"there is no step {step_number}. The log has steps 1 to {len(steps)}."
    lines = _lines(step)
    if not any(lines):
        return "", f"step {step_number} has no output. Choose a step that has."
    if not 1 <= line_number <= len(lines):
        return "", f"step {step_number} has no line {line_number}. It has lines 1 to {len(lines)}."
    if line_number not in _shown(lines):
        return "", f"line {line_number} of step {step_number} was left out, so you haven't seen it."
    if not lines[line_number - 1]:
        return "", f"line {line_number} of step {step_number} is empty."
    return lines[line_number - 1], ""


def _lines(step: Step) -> list[str]:
    return [line.strip() for line in clean(step.output).strip().splitlines()]


def _shown(lines: list[str]) -> list[int]:
    """Numbers of the lines the Reviewer sees: all, or the first and last ones."""
    sizes = [min(len(line), LINE_LENGTH) + 1 for line in lines]
    if sum(sizes) <= OUTPUT_START + OUTPUT_END:
        return list(range(1, len(lines) + 1))
    first = [n for n in range(1, len(lines) + 1) if sum(sizes[:n]) <= OUTPUT_START]
    last = [n for n in range(1, len(lines) + 1) if sum(sizes[n - 1 :]) <= OUTPUT_END]
    return sorted({*first, *last})


def _describe(readme: Readme, run: AgentRun, findings: list[str]) -> str:
    steps = "\n\n".join(_describe_step(step) for step in run.steps)
    claim = "The newcomer did not finish."
    if run.claim:
        claim = f"The newcomer finished with: {run.claim.result}. {run.claim.likely_cause}"
    facts = "\n".join(f"- {finding}" for finding in findings) or "- none"
    return (
        f"<readme>\n{readme.text}\n</readme>\n\n<log>\n{steps}\n\n{claim}\n</log>\n\n"
        f"Facts checked by the test program:\n{facts}"
    )


def _describe_step(step: Step) -> str:
    lines = [f"Step {step.number} [{step.decision.kind}] {step.input}"]
    if step.quote and step.decision.kind != "look":
        lines.append(f"README words given: {step.quote}")
    if step.refused:
        lines.append(f"Not run: {step.decision.reason}")
        return "\n".join(lines)
    lines += [f"Result: {step.outcome}", "Output:"]
    output = _lines(step)
    previous = 0
    for number in _shown(output) if any(output) else []:
        if number != previous + 1:
            lines.append("[lines left out]")
        text = output[number - 1]
        lines.append(f"{number}| {text[:LINE_LENGTH]}{' [...]' if len(text) > LINE_LENGTH else ''}")
        previous = number
    return "\n".join(lines if previous else [*lines, "(nothing)"])
