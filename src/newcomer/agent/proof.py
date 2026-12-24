"""Checks a "passed" claim against what really happened."""

from dataclasses import dataclass, field
from urllib.parse import urlsplit

from newcomer.agent.basis import action_of
from newcomer.agent.log import Claim, Step
from newcomer.agent.readme import Readme, normalize_words, output_matches
from newcomer.agent.shell import UnparsableError, split_command
from newcomer.sandbox.session import BackgroundProcess, ShellSession


@dataclass
class Proof:
    missing: list[str] = field(default_factory=list)
    """Why the claim isn't proven. Empty if it is."""
    evidence: str = ""
    wrong_outputs: list[str] = field(default_factory=list)
    """Commands whose output differs from what the README shows."""


async def check_proof(
    claim: Claim,
    steps: list[Step],
    readme: Readme,
    session: ShellSession,
    processes: list[BackgroundProcess],
) -> Proof:
    by_number = {step.number: step for step in steps}
    chosen = [by_number[number] for number in claim.proof_steps if number in by_number]
    if not chosen:
        return Proof(missing=["Give the numbers of the steps that show the project working."])

    proof = Proof(wrong_outputs=_wrong_outputs(steps, readme))
    problems = []
    for step in chosen:
        if step.tool == "check_url":
            problem = await _check_page(step, steps, readme, session, processes)
        else:
            problem = _check_command_output(step)
        if problem is None:
            proof.evidence = f"step {step.number}: {step.input}"
            if step.tool == "run_command" and (missing := _promised_output_not_seen(steps, readme)):
                return Proof(missing=[missing])
            return proof
        problems.append(f"Step {step.number} is not proof: {problem}")
    return Proof(missing=problems)


def _check_command_output(step: Step) -> str | None:
    if step.tool != "run_command":
        return "a server that started still has to answer. Use check_url."
    if not step.from_readme:
        return "it isn't a command from the README."
    if step.exit_code != 0:
        return f"it ended with {step.outcome}."
    if not step.output.strip():
        return "it printed nothing."
    try:
        parts = split_command(step.input)
    except UnparsableError:
        return None
    if all(action_of(part) != "run" or _only_asks_version(part.words) for part in parts):
        return "installing, building or checking a version doesn't show the project working."
    return None


def _only_asks_version(words: list[str]) -> bool:
    return (
        not words
        or words[0] in ("export", "cd", "source", ".", "echo")
        or (len(words) == 2 and words[1] in ("--version", "-v", "-V", "--help", "-h", "version"))
    )


async def _check_page(
    step: Step, steps: list[Step], readme: Readme, session: ShellSession, processes: list[BackgroundProcess]
) -> str | None:
    if step.status is None or step.status >= 400:
        return f"the page answered with {step.outcome}."
    if readme.urls and not any(_same_url(step.input, url) for url in readme.urls):
        return f"the README says to open {readme.urls[0]}."
    from_readme = {step.number for step in steps if step.from_readme}
    running = [p for p in processes if p.step in from_readme and await session.is_running(p)]
    if not running:
        return "no server started by a README command is still running."
    again = await session.request(step.input)
    if again.status is None or again.status >= 400:
        return "the page didn't answer when it was requested again."
    if not again.body.strip():
        return "the page is empty."
    return None


def _same_url(one: str, other: str) -> bool:
    a, b = urlsplit(one), urlsplit(other)
    return (a.port, a.path.rstrip("/"), a.query) == (b.port, b.path.rstrip("/"), b.query)


def _wrong_outputs(steps: list[Step], readme: Readme) -> list[str]:
    """Commands that worked, but never printed what the README shows for them."""
    wrong = []
    for expected in readme.expected_outputs:
        runs = _successful_runs(steps, expected.command.command)
        if runs and not any(output_matches(expected.text, step.output) for step in runs):
            wrong.append(expected.command.command)
    return wrong


def _promised_output_not_seen(steps: list[Step], readme: Readme) -> str | None:
    """If the README shows output, at least one such command has to be run and compared."""
    commands = [expected.command.command for expected in readme.expected_outputs]
    if commands and not any(_successful_runs(steps, command) for command in commands):
        return f'The README shows the output of "{commands[0]}". Run it, so that the output can be compared.'
    return None


def _successful_runs(steps: list[Step], command: str) -> list[Step]:
    return [
        step
        for step in steps
        if step.tool == "run_command"
        and step.exit_code == 0
        and step.decision.readme_command
        and step.decision.readme_command.command == command
    ]


def runtimes_never_mentioned(steps: list[Step], readme: Readme) -> list[str]:
    """Runtimes that only worked because they were preinstalled."""
    runtimes = {
        "Node.js": ({"node", "npm", "npx", "yarn", "pnpm"}, {"node", "nodejs"}),
        "Python": ({"python", "python3", "pip", "pip3"}, {"python", "python3"}),
    }
    mentioned = set(normalize_words(readme.prose))
    used = set()
    for step in steps:
        if step.from_readme:
            try:
                used |= {part.program for part in split_command(step.input)}
            except UnparsableError:
                continue
    return [name for name, (programs, names) in runtimes.items() if used & programs and not mentioned & names]
