from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from typing import Literal, Protocol

StreamName = Literal["stdout", "stderr"]

OutputHandler = Callable[[str, StreamName], Awaitable[None]]
"""Receives output as it arrives. Taking long to return slows the reader down."""


@dataclass(frozen=True)
class SandboxLimits:
    cpus: float = 2
    memory_mb: int | None = None
    """None: as much as fits, up to 4096."""
    processes: int = 512
    disk_mb: int = 8192
    """Checked every few seconds, so a fast writer can overshoot."""
    lifetime_seconds: int = 3600
    """The container stops itself after this long, even if Newcomer was killed."""


@dataclass(frozen=True)
class ExecResult:
    exit_code: int | None
    """None when the command was stopped before it finished."""
    stopped_by: Literal["timeout", "disk-limit"] | None
    stdout: str
    stderr: str
    truncated: bool
    """True if stdout or stderr was too long, so that its middle was replaced by a marker."""
    duration_seconds: float


class Sandbox(Protocol):
    @property
    def name(self) -> str: ...

    async def copy_in(self, tar: Iterable[bytes]) -> None:
        """Unpacks a tar stream into the repo folder."""

    async def write_file(self, path: str, content: str) -> None:
        """Writes a file inside the container."""

    async def exec(
        self, command: str, *, timeout_seconds: float, on_output: OutputHandler | None = None
    ) -> ExecResult:
        """Runs one command. After a timeout it may still be running until dispose()."""

    async def dispose(self) -> None:
        """Removes the container and confirms it is gone. Safe to call twice."""
