"""The Newcomer agent: follows a README with a model, and records what happens."""

import asyncio
import re
import time
from collections import Counter
from collections.abc import Callable, Collection
from dataclasses import dataclass, field
from typing import Any

from newcomer.agent.basis import Decision, Purpose, check_command
from newcomer.agent.log import Claim, ReviewerAnswer, Step, readme_step_failed, shorten
from newcomer.agent.prompts import NEWCOMER, NEWCOMER_TOOLS, readme_message
from newcomer.agent.proof import Proof, check_proof
from newcomer.agent.readme import Readme
from newcomer.models.types import ModelError, Provider, ToolCall, ToolReply
from newcomer.sandbox.session import OUTPUT_DIR, BackgroundProcess, ShellSession

MAX_README_SHARE = 0.4
MAX_BAD_TURNS = 3
MAX_REJECTED_FINISHES = 2
MAX_SAME_FAILURE = 3
MAX_REFUSALS_IN_A_ROW = 6


@dataclass(frozen=True)
class AgentLimits:
    max_steps: int = 40
    max_seconds: float = 30 * 60
    command_seconds: float = 300


@dataclass
class AgentRun:
    steps: list[Step] = field(default_factory=list)
    claim: Claim | None = None
    """None if the agent never finished properly."""
    ended_because: str = ""
    """Why it stopped, if it didn't finish properly."""
    proof: Proof | None = None
    rejected_finishes: list[str] = field(default_factory=list)
    reviewer_answers: list[ReviewerAnswer] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0
    seconds: float = 0


class _StopError(Exception):
    pass


async def follow_readme(
    readme: Readme,
    session: ShellSession,
    provider: Provider,
    tracked: Collection[str],
    limits: AgentLimits,
    log: Callable[[str], None],
) -> AgentRun:
    run = AgentRun()
    started = time.monotonic()
    agent = _Agent(readme, session, provider, tracked, limits, log, run)
    try:
        async with asyncio.timeout(limits.max_seconds):
            await agent.work()
    except TimeoutError:
        run.ended_because = f"reached the time limit of {limits.max_seconds / 60:g} minutes"
    except (_StopError, ModelError) as error:
        run.ended_because = str(error)
    run.seconds = time.monotonic() - started
    return run


class _Agent:
    def __init__(
        self,
        readme: Readme,
        session: ShellSession,
        provider: Provider,
        tracked: Collection[str],
        limits: AgentLimits,
        log: Callable[[str], None],
        run: AgentRun,
    ) -> None:
        self.readme, self.session, self.provider, self.tracked = readme, session, provider, tracked
        self.limits, self.log, self.run = limits, log, run
        self.processes: list[BackgroundProcess] = []
        self.failures: Counter[tuple[str, str]] = Counter()
        self.refusals = 0

    async def work(self) -> None:
        if len(self.readme.text) / 3 > self.provider.context_tokens * MAX_README_SHARE:
            raise _StopError("the README is too long for the model's context window")
        conversation = self.provider.start(NEWCOMER, NEWCOMER_TOOLS)
        message: str | list[ToolReply] = readme_message(self.readme.text)
        bad_turns = 0
        while self.run.claim is None:
            turn = await conversation.send(message)
            self.run.input_tokens += turn.input_tokens
            self.run.output_tokens += turn.output_tokens
            if turn.stop == "refusal":
                raise _StopError("the model refused to continue")
            if not turn.tool_calls:
                message = "Continue with a tool call. If you are done or cannot continue, call finish."
                bad_turns += 1
            else:
                replies = []
                for call in turn.tool_calls:
                    replies.append(await self._answer(call))
                message = replies
                valid = not all(reply.summary == "invalid" for reply in replies)
                bad_turns = 0 if valid else bad_turns + 1
            if bad_turns >= MAX_BAD_TURNS:
                raise _StopError("the model stopped making valid tool calls")

    async def _answer(self, call: ToolCall) -> ToolReply:
        if self.run.claim is not None:
            return ToolReply(call.id, "The test has ended.", "ended")
        arguments = call.arguments
        if problem := _invalid(call):
            return ToolReply(call.id, f"Invalid tool call: {problem}", "invalid")
        assert arguments is not None
        if call.name == "finish":
            return ToolReply(call.id, await self._finish(arguments), "finish was not accepted")

        if len(self.run.steps) >= self.limits.max_steps:
            raise _StopError(f"reached the limit of {self.limits.max_steps} steps")
        number = len(self.run.steps) + 1
        if call.name == "check_url":
            step, reply = await self._check_url(number, arguments["url"])
        else:
            step, reply = await self._act(number, call.name, arguments)
        self.run.steps.append(step)
        self.log(f"Step {number}: {step.input}  [{step.decision.kind}] {step.outcome}")
        if step.refused:
            self.log(f"        {step.decision.reason}")
        self._watch_for_loops(step)
        kept = "output removed to save space" if step.output else "no output"
        return ToolReply(call.id, reply, f"Step {number}: {step.input}: {step.outcome}, {kept}.")

    async def _act(self, number: int, tool: str, arguments: dict[str, Any]) -> tuple[Step, str]:
        command: str = arguments["command"].strip()
        purpose: Purpose = arguments["purpose"]
        quote: str = arguments["readme_quote"]
        decision = check_command(
            command,
            purpose,
            quote,
            self.readme,
            self.tracked,
            self.session.cwd,
            readme_failed=readme_step_failed(self.run.steps),
        )
        if problem := await self.session.why_not_create(decision.new_files):
            decision = Decision("refused", problem)
        background = tool == "start_background_process"
        step = Step(
            number,
            "start_background_process" if background else "run_command",
            command,
            purpose,
            quote,
            decision,
        )
        if step.refused:
            advice = "" if decision.refused_read else "\nIf you can't continue without it, finish."
            return step, f"Step {number} was not run. {decision.reason}{advice}"

        started = time.monotonic()
        if background:
            process = await self.session.start(command, number)
            self.processes.append(process)
            step.running = await self.session.is_running(process)
            step.output = await self.session.background_output(process)
            step.exit_code = None if step.running else await self.session.exit_code(process)
            state = "It is still running." if step.running else f"It ended with exit code {step.exit_code}."
            heading = f"Step {number}. {state} Output so far:"
        else:
            result = await self.session.run(command, timeout_seconds=self.limits.command_seconds)
            step.exit_code, step.output, step.timed_out = (
                result.exit_code,
                result.output,
                result.exit_code is None,
            )
            step.is_server = result.is_server
            heading = f"Step {number}. Exit code {step.exit_code}. Output:"
            if step.is_server:
                heading = (
                    f"Step {number}. Stopped, because this is a server and would never end."
                    " Use start_background_process instead. Output:"
                )
            elif step.timed_out:
                heading = (
                    f"Step {number}. Stopped after {self.limits.command_seconds:g} seconds."
                    " If this keeps running, such as a server, use start_background_process. Output:"
                )
        step.seconds = time.monotonic() - started

        saved = f"{OUTPUT_DIR}/step-{number}.txt"
        shown = shorten(step.output, saved)
        if shown != step.output and not background:
            await self.session.sandbox.write_file(saved, step.output)
        return step, f"{heading}\n{shown or '(nothing)'}"

    async def _check_url(self, number: int, url: str) -> tuple[Step, str]:
        started = time.monotonic()
        running = [process for process in self.processes if await self.session.is_running(process)]
        response = await self.session.request(url, wait_seconds=15 if running else 0)
        step = Step(number, "check_url", url, status=response.status, output=response.body or response.detail)
        step.seconds = time.monotonic() - started
        reply = f"Step {number}. Status {response.status}.\n{shorten(step.output)}"
        if response.status is None:
            reply = f"Step {number}. No answer. {response.detail}"
        for process in self.processes[-2:]:
            state = "running" if process in running else "no longer running"
            output = shorten(await self.session.background_output(process))
            reply += f"\n\nServer from step {process.step} ({state}), output:\n{output or '(nothing)'}"
        return step, reply

    async def _finish(self, arguments: dict[str, Any]) -> str:
        claim = Claim(
            arguments["result"], arguments["proof_steps"], arguments["readme_step"], arguments["likely_cause"]
        )
        self.log(f"Finish: {claim.result}. {claim.likely_cause}")
        problems: list[str] = []
        if claim.result == "passed":
            self.run.proof = await check_proof(
                claim, self.run.steps, self.readme, self.session, self.processes
            )
            problems = self.run.proof.missing
        elif (
            claim.result == "stuck"
            and not any(
                step.failed or (step.refused and not step.decision.refused_read) for step in self.run.steps
            )
            and (waiting := self._commands_not_run())
        ):
            problems = [f"Nothing has failed, and the README has more to do: {'; '.join(waiting)}"]
        if not problems:
            self.run.claim = claim
            return "Accepted."
        self.run.rejected_finishes.append(f"{claim.result}: {' '.join(problems)}")
        self.log(f"        Not accepted. {' '.join(problems)}")
        if len(self.run.rejected_finishes) >= MAX_REJECTED_FINISHES + 1:
            raise _StopError(f"the agent kept claiming {claim.result} without proof")
        return f"Not accepted. {' '.join(problems)}\nContinue, or finish with another result."

    def _commands_not_run(self) -> list[str]:
        done = {step.decision.readme_command for step in self.run.steps}
        return [
            command.command
            for command in self.readme.commands
            if command.in_block and command not in done and not re.match(r"(git clone|cd)\b", command.command)
        ]

    def _watch_for_loops(self, step: Step) -> None:
        self.refusals = self.refusals + 1 if step.refused else 0
        if self.refusals >= MAX_REFUSALS_IN_A_ROW:
            raise _StopError("the agent kept trying things that the README doesn't say")
        if step.failed:
            self.failures[(step.input, step.output[-500:])] += 1
            if self.failures[(step.input, step.output[-500:])] >= MAX_SAME_FAILURE:
                raise _StopError("the agent kept repeating a step that fails in the same way")


def _invalid(call: ToolCall) -> str | None:
    """Checks a tool call against the tool's schema. Models get this wrong sometimes."""
    tool = next((tool for tool in NEWCOMER_TOOLS if tool.name == call.name), None)
    return (
        f'there is no tool "{call.name}".'
        if tool is None
        else invalid_arguments(call.arguments, tool.parameters)
    )


def invalid_arguments(arguments: dict[str, Any] | None, schema: dict[str, Any]) -> str | None:
    if arguments is None:
        return "the arguments are not valid JSON."
    types = {"string": str, "integer": int, "boolean": bool, "array": list}
    for name, rule in schema["properties"].items():
        if name not in arguments:
            return f'"{name}" is missing.'
        value = arguments[name]
        if not isinstance(value, types[rule["type"]]):
            return f'"{name}" must be of type {rule["type"]}.'
        if "enum" in rule and value not in rule["enum"]:
            return f'"{name}" must be one of {", ".join(rule["enum"])}.'
        if isinstance(value, list) and not all(type(item) is int for item in value):
            return f'"{name}" must be a list of numbers.'
    return None


__all__ = ["AgentLimits", "AgentRun", "Decision", "follow_readme", "invalid_arguments"]
