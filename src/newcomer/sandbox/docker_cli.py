import asyncio
import codecs
import contextlib
import os
import re
import signal
from collections import deque
from collections.abc import Coroutine, Iterable
from dataclasses import dataclass, field
from typing import Any, TypeVar

from newcomer.errors import UserError
from newcomer.sandbox.types import OutputHandler, StreamName

KEEP_START = 256 * 1024
KEEP_END = 768 * 1024
"""Characters kept of each stream. The end gets more, because errors and test summaries are there."""

T = TypeVar("T")


class _Capture:
    """The start and the end of one stream, however long it gets."""

    def __init__(self) -> None:
        self._start = ""
        self._end: deque[str] = deque()
        self._end_length = 0
        self._dropped = 0

    def add(self, text: str) -> None:
        room = KEEP_START - len(self._start)
        self._start += text[:room]
        if text := text[room:]:
            self._end.append(text)
            self._end_length += len(text)
        # Drops only whole pieces that can never be shown again; text() cuts exactly.
        while self._end and self._end_length - len(self._end[0]) >= KEEP_END:
            piece = len(self._end.popleft())
            self._end_length -= piece
            self._dropped += piece

    @property
    def removed(self) -> int:
        return self._dropped + max(0, self._end_length - KEEP_END)

    def text(self) -> str:
        end = "".join(self._end)[-KEEP_END:]
        marker = f"\n[... {self.removed} characters removed ...]\n" if self.removed else ""
        return self._start + marker + end


class Output:
    """What a command has printed so far. Still readable if the command is stopped.

    A command can print the marker itself, so rely on `truncated`, not on the text.
    """

    def __init__(self) -> None:
        self._streams: dict[StreamName, _Capture] = {"stdout": _Capture(), "stderr": _Capture()}

    def add(self, text: str, stream: StreamName) -> None:
        self._streams[stream].add(text)

    @property
    def stdout(self) -> str:
        return self._streams["stdout"].text()

    @property
    def stderr(self) -> str:
        return self._streams["stderr"].text()

    @property
    def truncated(self) -> bool:
        return any(stream.removed for stream in self._streams.values())


@dataclass
class DockerResult:
    exit_code: int
    output: Output = field(default_factory=Output)


async def docker(
    *args: str,
    stdin: Iterable[bytes] = (),
    on_output: OutputHandler | None = None,
    output: Output | None = None,
) -> DockerResult:
    """Runs the docker CLI. Cancelling this kills the CLI, not what it started."""
    output = output if output is not None else Output()
    try:
        process = await asyncio.create_subprocess_exec(
            "docker",
            *args,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            # Own process group: Ctrl+C in the terminal must reach only Newcomer,
            # which then shuts docker down in the right order.
            start_new_session=True,
        )
    except FileNotFoundError:
        raise UserError("Docker is not installed, or not on your PATH.") from None
    assert process.stdin and process.stdout and process.stderr

    async def read(reader: asyncio.StreamReader, stream: StreamName) -> None:
        decoder = codecs.getincrementaldecoder("utf-8")("replace")
        while chunk := await reader.read(65536):
            if text := decoder.decode(chunk):
                output.add(text, stream)
                if on_output:
                    await on_output(text, stream)

    async def send(writer: asyncio.StreamWriter) -> None:
        # A broken pipe only means docker quit early; its exit code explains why.
        with contextlib.suppress(BrokenPipeError, ConnectionResetError):
            for chunk in stdin:
                writer.write(chunk)
                await writer.drain()
        writer.close()
        with contextlib.suppress(BrokenPipeError, ConnectionResetError):
            await writer.wait_closed()

    tasks = [
        asyncio.create_task(read(process.stdout, "stdout")),
        asyncio.create_task(read(process.stderr, "stderr")),
        asyncio.create_task(send(process.stdin)),
    ]
    try:
        await asyncio.gather(*tasks)
        return DockerResult(await process.wait(), output)
    finally:
        for task in tasks:
            task.cancel()
        # The whole group, because "docker build" runs a helper process.
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(process.pid, signal.SIGKILL)
        await uninterrupted(_settle(process, tasks))


async def _settle(process: asyncio.subprocess.Process, tasks: list[asyncio.Task[None]]) -> None:
    await asyncio.gather(*tasks, return_exceptions=True)
    # asyncio stops reading when its buffer is full, and then never notices that
    # the process ended. Discard what is left so that wait() can return.
    for reader in (process.stdout, process.stderr):
        while reader and await reader.read(65536):
            pass
    await process.wait()


async def docker_ok(*args: str, stdin: Iterable[bytes] = ()) -> str:
    """Like docker(), but any failure is an error. Returns stripped stdout."""
    result = await docker(*args, stdin=stdin)
    if result.exit_code == 0:
        return result.output.stdout.strip()
    detail = result.output.stderr.strip() or f"exit code {result.exit_code}"
    if re.search(r"cannot connect to the docker daemon|failed to connect to the docker api", detail, re.I):
        raise UserError("Docker is installed but not running. Start it and try again.")
    raise RuntimeError(f"docker {args[0]} failed: {detail}")


async def uninterrupted(work: Coroutine[Any, Any, T]) -> T:
    """Finishes `work` even if we are cancelled meanwhile, then lets the cancel through."""
    task = asyncio.ensure_future(work)
    cancelled: asyncio.CancelledError | None = None
    while not task.done():
        try:
            await asyncio.wait({task})
        except asyncio.CancelledError as error:
            cancelled = error
    result = task.result()
    if cancelled:
        raise cancelled
    return result
