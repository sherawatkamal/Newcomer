"""The Reviewer: one model call that sees only the README and the log."""

from dataclasses import dataclass
from difflib import SequenceMatcher

from newcomer.agent.log import ReviewerAnswer, Step
from newcomer.agent.newcomer import AgentRun, invalid_arguments
from newcomer.agent.prompts import REVIEW_TOOL, REVIEWER
from newcomer.agent.readme import Readme
from newcomer.models.types import ModelError, Provider, ToolReply
from newcomer.terminal import clean

MAX_ATTEMPTS = 3
MIN_PART = 20
"""Shorter parts of a line, such as "ok", could be found almost anywhere."""
OUTPUT_START, OUTPUT_END = 400, 1200


@dataclass(frozen=True)
class Review:
    project_worked: bool
    cause: str
    readme_quote: str
    log_step: int
    log_quote: str
    unsupported_steps: list[int]
    problem: str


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
            invalid = _unfounded(review, readme, run)
            if invalid is None:
                run.reviewer_answers.append(ReviewerAnswer(call.arguments, turn.text, ""))
                return review
        problem = invalid or ""
        run.reviewer_answers.append(ReviewerAnswer(call.arguments, turn.text, problem))
        message = [
            ToolReply(other.id, f"Not accepted: {problem} Try again.", "invalid") for other in turn.tool_calls
        ]
    raise ModelError(f"the Reviewer gave no valid review: {problem}")


def _unfounded(review: Review, readme: Readme, run: AgentRun) -> str | None:
    if readme.find(review.readme_quote) is None:
        return "readme_quote is not in the README. Copy the words exactly."
    return _check_log_quote(review.log_step, review.log_quote.strip(), run.steps)


def _check_log_quote(number: int, quote: str, steps: list[Step]) -> str | None:
    """The quote has to be a line of that step's output, or a long enough part of one."""
    lines = {step.number: _lines(step) for step in steps}
    if number not in lines:
        return f"there is no step {number}. The log has steps 1 to {len(steps)}."
    if not quote:
        return "log_quote is empty."
    if len(quote.splitlines()) > 1:
        return "log_quote has more than one line. Give one line."
    if _is_in(quote, lines[number]):
        return None
    if not lines[number]:
        return f"step {number} has no output. Choose a step that has."
    if elsewhere := [str(other) for other, found in lines.items() if _is_in(quote, found)]:
        return f"log_quote is not in the output of step {number}. It is in step {', '.join(elsewhere)}."
    if any(quote in line for line in lines[number]):
        return (
            f"log_quote is only a small part of a line in step {number}."
            f" Copy the whole line, or at least {MIN_PART} characters of it."
        )
    for line in lines[number]:
        at = line.find(quote[:10])
        close = SequenceMatcher(None, quote, line[:2000], autojunk=False).ratio() > 0.9
        if at != -1 or close:
            real = line[max(at, 0) :]
            pairs = zip(quote, real, strict=False)
            same = next((i for i, (a, b) in enumerate(pairs) if a != b), min(len(quote), len(real)))
            return (
                f"log_quote differs from the line in step {number} after {quote[:same][-30:]!r}:"
                f" you wrote {quote[same:][:30]!r}, but the log has {real[same:][:30]!r}."
                " Copy it exactly, or choose a shorter part."
            )
    return f"no line in the output of step {number} says that."


def _is_in(quote: str, lines: list[str]) -> bool:
    return quote in lines or (len(quote) >= MIN_PART and any(quote in line for line in lines))


def _lines(step: Step) -> list[str]:
    return [line.strip() for line in clean(step.output).splitlines() if line.strip()]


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
    output = clean(step.output)
    if len(output) > OUTPUT_START + OUTPUT_END:
        # Cut between lines, so that every line shown can be quoted.
        start = output[:OUTPUT_START].rpartition("\n")[0] or output[:OUTPUT_START]
        end = output[-OUTPUT_END:].partition("\n")[2] or output[-OUTPUT_END:]
        output = f"{start}\n[...]\n{end}"
    return "\n".join([*lines, f"Result: {step.outcome}", f"Output:\n{output or '(nothing)'}"])
