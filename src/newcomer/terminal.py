import asyncio
import contextlib
import os
import re
import select

from newcomer.sandbox.types import StreamName

_DESCRIPTORS: dict[StreamName, int] = {"stdout": 1, "stderr": 2}

_ESCAPES = re.compile(
    r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)"  # window title, clipboard and similar
    r"|(?:\x1b\[|\x9b)[0-?]*[ -/]*[@-~]"  # colors and cursor movement
    r"|\x1b[ -/]*[0-~]"
)
_CONTROLS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")


class OutputClosedError(Exception):
    """Whoever was reading our output is gone, as in "newcomer ... | head"."""


def clean(text: str) -> str:
    """Untrusted output must not control the user's terminal."""
    return _CONTROLS.sub("", _ESCAPES.sub("", text))


async def write_output(text: str, stream: StreamName) -> None:
    """Prints untrusted output without ever blocking, so Ctrl+C and timeouts still
    work when the reader is paused, as in "newcomer ... | less"."""
    descriptor = _DESCRIPTORS[stream]
    data = memoryview(clean(text).encode("utf-8", "replace"))
    try:
        while data:
            if select.select([], [descriptor], [], 0)[1]:
                data = data[os.write(descriptor, data[: select.PIPE_BUF]) :]
            else:
                await asyncio.sleep(0.01)
    except BrokenPipeError:
        raise OutputClosedError from None


def log(message: str) -> None:
    """Prints a status line, or gives up if nobody reads it. Cleanup must go on."""
    data = f"[newcomer] {clean(message)}\n".encode("utf-8", "replace")
    with contextlib.suppress(OSError):
        while data and select.select([], [2], [], 0.5)[1]:
            data = data[os.write(2, data[: select.PIPE_BUF]) :]
