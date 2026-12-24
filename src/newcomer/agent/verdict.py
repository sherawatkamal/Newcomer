"""Turns the log, our own checks, the clean replay and the review into a result."""

import re
from dataclasses import dataclass, field
from typing import Literal

from newcomer.agent.basis import action_of
from newcomer.agent.log import Step
from newcomer.agent.newcomer import AgentRun
from newcomer.agent.proof import runtimes_never_mentioned
from newcomer.agent.readme import Readme, ReadmeCommand
from newcomer.agent.reviewer import Review
from newcomer.agent.shell import UnparsableError, split_command

Result = Literal["passed", "passed with README gaps", "stuck", "blocked", "inconclusive"]


@dataclass
class Verdict:
    result: Result
    reason: str
    stuck_at: str = ""
    """The README command or words where it got stuck."""
    readme_problems: list[str] = field(default_factory=list)
    agent_mistakes: list[str] = field(default_factory=list)
    environment_problems: list[str] = field(default_factory=list)
    suggestions: list[str] = field(default_factory=list)
    """What the README should say, where our own code knows it."""


def failing_step(run: AgentRun) -> Step | None:
    """The last README step that didn't work."""
    return next((step for step in reversed(run.steps) if step.failed), None)


def skipped_commands(run: AgentRun, readme: Readme) -> list[str]:
    """README commands before the failing one that the agent left out."""
    failed = failing_step(run)
    at = failed.decision.readme_command if failed else None
    if at is None:
        return []
    done = [step.decision.readme_command for step in run.steps if step.exit_code == 0 or step.running]
    done_commands = {command.command for command in done if command}
    done_actions = {(command.section, _action(command)) for command in done if command}
    skipped = []
    for command in readme.commands:
        if not command.in_block or command.position >= at.position or command.command in done_commands:
            continue
        # Another way to do the same thing, such as yarn instead of npm.
        if (command.section, _action(command)) in done_actions or _is_not_needed(command.command):
            continue
        skipped.append(command.command)
    return skipped


def _action(command: ReadmeCommand) -> str:
    try:
        return action_of(split_command(command.command)[-1])
    except UnparsableError:
        return command.command


def _is_not_needed(command: str) -> bool:
    return re.match(r"(git clone|cd)\b", command) is not None


def code_findings(run: AgentRun, readme: Readme, replayed: bool | None) -> list[str]:
    findings = []
    if run.proof and run.proof.evidence:
        findings.append(f"The program confirmed {run.proof.evidence}")
    findings += [f'The output of "{c}" differs from what the README shows.' for c in _wrong_outputs(run)]
    findings += [f'The newcomer skipped this README command: "{c}"' for c in skipped_commands(run, readme)]
    findings += [
        f"Step {step.number} was refused only because the newcomer tried to open a project file too early."
        " That is not a problem with the README."
        for step in run.steps
        if step.decision.refused_read
    ]
    if replayed is not None:
        again = "failed again" if replayed else "did NOT fail again"
        findings.append(f"The same steps were repeated on another fresh computer. The failing step {again}.")
    return findings


def _wrong_outputs(run: AgentRun) -> list[str]:
    return run.proof.wrong_outputs if run.proof else []


_UNAVAILABLE = re.compile(
    r"\b(api[ _-]?keys?|secrets?|tokens?|accounts?|credentials?|passwords?|subscriptions?|paid"
    r"|licen[cs]e key|docker)\b",
    re.IGNORECASE,
)


def decide(
    run: AgentRun, readme: Readme, replayed: bool | None, review: Review | None, review_error: str
) -> Verdict:
    if run.claim is None:
        return Verdict("inconclusive", f"The agent stopped: {run.ended_because}.")
    if review is None:
        return Verdict("inconclusive", f"The result could not be reviewed: {review_error}")
    if run.claim.result == "passed":
        return _decide_passed(run, readme, review)

    failed = failing_step(run)
    stuck_at = run.claim.readme_step
    if failed and failed.decision.readme_command:
        stuck_at = failed.decision.readme_command.command
    if run.claim.result == "blocked":
        if review.cause == "unavailable" and _UNAVAILABLE.search(readme.text):
            return Verdict("blocked", review.problem, stuck_at)
        return _disagree(
            review, stuck_at, "The README doesn't clearly say that something unavailable is needed."
        )

    if skipped := skipped_commands(run, readme):
        mistake = f"The agent skipped README steps: {'; '.join(skipped)}"
        return Verdict("inconclusive", mistake, stuck_at, agent_mistakes=[mistake])
    if replayed is False:
        reason = "The failure didn't happen again on a second fresh computer."
        return Verdict("inconclusive", reason, stuck_at, environment_problems=[reason])
    if review.cause != "readme":
        return _disagree(review, stuck_at, "The Reviewer doesn't blame the README.")
    return Verdict("stuck", review.problem, stuck_at, readme_problems=[review.problem])


def _disagree(review: Review, stuck_at: str, reason: str) -> Verdict:
    verdict = Verdict("inconclusive", f"{reason} {review.problem}", stuck_at)
    if review.cause == "newcomer":
        verdict.agent_mistakes.append(review.problem)
    elif review.cause == "environment":
        verdict.environment_problems.append(review.problem)
    return verdict


def _decide_passed(run: AgentRun, readme: Readme, review: Review) -> Verdict:
    if not review.project_worked:
        return Verdict(
            "inconclusive", f"The Reviewer doesn't agree that the project worked. {review.problem}"
        )
    runtimes = runtimes_never_mentioned(run.steps, readme)
    gaps = [f"The README doesn't say that {name} is needed." for name in runtimes]
    suggestions = [f"Name {name} as a requirement, with the version it needs." for name in runtimes]
    for step in run.steps:
        if step.decision.source_files and not step.refused:
            files = ", ".join(step.decision.source_files)
            gaps.append(
                f"After a README step failed, the agent had to read files it doesn't mention: {files}"
            )
        if step.decision.kind == "interpreted" and step.number in review.unsupported_steps:
            gaps.append(f"The README doesn't really ask for this step, but it was needed: {step.input}")
            suggestions.append(f"Give this command: {step.input}")
    for command in _wrong_outputs(run):
        gaps.append(f'The README shows different output for "{command}".')
        suggestions.append(f'Update the output shown for "{command}".')
    evidence = run.proof.evidence if run.proof else ""
    if gaps:
        return Verdict(
            "passed with README gaps", f"Proven by {evidence}", readme_problems=gaps, suggestions=suggestions
        )
    return Verdict("passed", f"Proven by {evidence}")
