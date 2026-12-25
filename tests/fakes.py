"""A fake model and a fake shell, so the agents can be tested without either."""

import json
from collections.abc import Callable, Sequence
from typing import Any

from newcomer.models.types import Retry, ToolCall, ToolReply, ToolSpec, Turn
from newcomer.sandbox.session import BackgroundProcess, ShellResult, ShellSession, UrlResponse

Message = str | Sequence[ToolReply]
Reply = Turn | Callable[[Message], Turn]


def call(name: str, **arguments: Any) -> Turn:
    return Turn("", [ToolCall("id", name, arguments)], input_tokens=100, output_tokens=10)


def run(command: str, quote: str = "", purpose: str = "readme") -> Turn:
    return call("run_command", command=command, purpose=purpose, readme_quote=quote)


def start(command: str, quote: str = "") -> Turn:
    return call("start_background_process", command=command, purpose="readme", readme_quote=quote)


def finish(result: str, proof: Sequence[int] = (), step: str = "", cause: str = "") -> Turn:
    return call(
        "finish", result=result, proof_steps=list(proof), readme_step=step, likely_cause=cause or "unknown"
    )


def review(quote: str, step: int, line: int = 1, **changes: Any) -> Turn:
    arguments = {
        "project_worked": True,
        "cause": "none",
        "readme_quote": quote,
        "log_step": step,
        "log_line": line,
        "unsupported_steps": [],
        "problem": "None.",
        "readme_should_say": "",
    }
    return call("submit_review", **{**arguments, **changes})


class FakeProvider:
    """Plays back fixed replies, and remembers everything it was sent."""

    def __init__(self, *replies: Reply, context_tokens: int = 32768) -> None:
        self.context_tokens = context_tokens
        self.settings = {"model": "fake", "seed": 7, "local": True}
        self.replies = list(replies)
        self.received: list[str] = []
        self.system = ""

    def start(
        self,
        system: str,
        tools: Sequence[ToolSpec],
        *,
        history_tokens: int | None = None,
        on_retry: Callable[[Retry], None] | None = None,
    ) -> "FakeProvider":
        self.system = system
        return self

    async def send(self, message: Message) -> Turn:
        self.received.append(
            message if isinstance(message, str) else json.dumps([reply.content for reply in message])
        )
        assert self.replies, f"the fake model has no more replies. Last message: {self.received[-1]}"
        reply = self.replies.pop(0)
        return reply(message) if callable(reply) else reply


class FakeSession(ShellSession):
    """Answers commands from a table instead of running them."""

    def __init__(
        self, results: dict[str, tuple[int | None, str]], pages: dict[str, tuple[int, str]] | None = None
    ) -> None:
        self.cwd = "."
        self.results = results
        self.pages = pages or {}
        self.ran: list[str] = []
        self.existing: set[str] = set()
        self.sandbox = _NoSandbox()

    async def run(self, command: str, *, timeout_seconds: float, stop_servers: bool = True) -> ShellResult:
        self.ran.append(command)
        code, output = self.results.get(command, (0, "ok"))
        return ShellResult(code, output, 0.1)

    async def why_not_create(self, paths: list[str]) -> str:
        return "It already exists." if any(path in self.existing for path in paths) else ""

    async def start(self, command: str, step: int, *, watch_seconds: float = 6) -> BackgroundProcess:
        self.ran.append(command)
        return BackgroundProcess(step, command, 1)

    async def is_running(self, process: BackgroundProcess) -> bool:
        return self.results.get(process.command, (None, ""))[0] is None

    async def exit_code(self, process: BackgroundProcess) -> int | None:
        return self.results[process.command][0]

    async def background_output(self, process: BackgroundProcess) -> str:
        return self.results.get(process.command, (None, ""))[1]

    async def request(self, url: str, *, wait_seconds: float = 0) -> UrlResponse:
        status, body = self.pages.get(url, (None, ""))
        return UrlResponse(status, body, "" if status else "Connection refused")


class _NoSandbox:
    name = "fake"

    async def copy_in(self, tar: object) -> None: ...

    async def write_file(self, path: str, content: str) -> None: ...

    async def exec(self, command: str, *, timeout_seconds: float, on_output: object = None) -> Any:
        raise AssertionError("the fake shell should not run anything")

    async def dispose(self) -> None: ...
