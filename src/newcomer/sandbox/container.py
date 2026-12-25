import asyncio
import contextlib
import io
import os
import re
import secrets
import signal
import tarfile
import tempfile
import time
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal

from newcomer.errors import UserError
from newcomer.sandbox.docker_cli import Output, docker, docker_ok, uninterrupted
from newcomer.sandbox.firewall import block_private_networks
from newcomer.sandbox.types import ExecResult, OutputHandler, SandboxLimits, StreamName

LABEL = "dev.newcomer.sandbox"
EXPIRES_LABEL = "dev.newcomer.expires"
DISK_CHECK_SECONDS = 3
CREATE_TIMEOUT_SECONDS = 60
REMOVE_TIMEOUT_SECONDS = 30
MAX_DEFAULT_MEMORY_MB = 4096
DEFAULT_MEMORY_SHARE = 0.65
"""Leaves room for Docker itself and for the user's other containers. Our containers share it."""

CAPABILITIES = ("CHOWN", "DAC_OVERRIDE", "FOWNER", "SETGID", "SETUID")
"""What apt needs to unpack packages and switch to its own user."""

PROXY_VARIABLES = ("HTTP_PROXY", "HTTPS_PROXY", "FTP_PROXY", "NO_PROXY", "ALL_PROXY")
"""Docker copies these from the host's config unless they are set."""


MAX_CHANGES_LENGTH = 30_000_000
"""Characters of docker's list of changed files that we read."""


@dataclass(frozen=True)
class FileChange:
    kind: Literal["A", "C", "D"]
    """Added, changed (or only touched), deleted. Of a deleted folder, only the folder is listed."""
    path: str


@dataclass(frozen=True)
class FileChanges:
    changes: tuple[FileChange, ...]
    complete: bool
    """False if there were too many to read all."""


@dataclass(frozen=True)
class FileInContainer:
    kind: Literal["file", "directory", "link", "other"]
    content: bytes = b""


async def create_sandbox(image: str, limits: SandboxLimits) -> "DockerSandbox":
    memory_mb = fit_memory(limits.memory_mb, await docker_memory())
    # We choose the name, so the container can be removed even if creating it
    # fails halfway and docker never tells us its id.
    sandbox = DockerSandbox(f"newcomer-{secrets.token_hex(6)}", limits)
    helper = f"{sandbox.name}-firewall"
    labels = (f"{LABEL}=1", f"{EXPIRES_LABEL}={int(time.time()) + limits.lifetime_seconds}")
    options = [
        "--detach", "--rm", "--init", "--pull", "never",
        "--name", sandbox.name,
        *(f"--label={label}" for label in labels),
        "--cap-drop", "ALL",
        *(f"--cap-add={capability}" for capability in CAPABILITIES),
        "--security-opt", "no-new-privileges",
        "--cpus", f"{limits.cpus:g}",
        "--memory", f"{memory_mb}m",
        "--memory-swap", f"{memory_mb}m",  # same as memory: no swap
        "--pids-limit", str(limits.processes),
        "--log-driver", "none",
        *(f"--env={name}=" for key in PROXY_VARIABLES for name in (key, key.lower())),
    ]  # fmt: skip
    try:
        # Not interruptible: wait for docker to answer, then clean up if we were stopped.
        await uninterrupted(
            asyncio.wait_for(
                docker_ok("run", *options, image, "sleep", str(limits.lifetime_seconds)),
                CREATE_TIMEOUT_SECONDS,
            )
        )
        await uninterrupted(
            asyncio.wait_for(block_private_networks(sandbox.name, helper, labels), CREATE_TIMEOUT_SECONDS)
        )
    except BaseException:
        try:
            await uninterrupted(_remove_container(helper))
        finally:
            await sandbox.dispose()
        raise
    return sandbox


async def docker_memory() -> int:
    """How much memory Docker has for all containers together, in bytes."""
    return int(await docker_ok("info", "--format", "{{.MemTotal}}"))


def fit_memory(requested_mb: int | None, docker_total_bytes: int) -> int:
    """Docker accepts limits larger than its own memory, and then fails in confusing ways."""
    total_mb = docker_total_bytes // (1024 * 1024)
    if requested_mb is None:
        return min(MAX_DEFAULT_MEMORY_MB, int(total_mb * DEFAULT_MEMORY_SHARE))
    if requested_mb > total_mb:
        raise UserError(f"--memory {requested_mb} is more than the {total_mb} MB Docker has.")
    return requested_mb


class DockerSandbox:
    def __init__(self, name: str, limits: SandboxLimits) -> None:
        self.name = name
        self._limits = limits
        self._disposed = False

    async def copy_in(self, tar: Iterable[bytes]) -> None:
        # Unpacked by the container's own tar, so a bad archive can't touch the host.
        await docker_ok(
            "exec", "--interactive", self.name, "tar", "-x", "--no-same-owner", "-f", "-", stdin=tar
        )

    async def write_file(self, path: str, content: str | bytes) -> None:
        script = 'mkdir -p "$(dirname "$1")" && cat > "$1"'
        await docker_ok(
            "exec", "--interactive", self.name, "bash", "-c", script, "write", path,
            stdin=[content if isinstance(content, bytes) else content.encode("utf-8", "replace")],
        )  # fmt: skip

    async def exec(
        self, command: str, *, timeout_seconds: float, on_output: OutputHandler | None = None
    ) -> ExecResult:
        started = time.monotonic()
        output = Output()
        run = asyncio.create_task(
            docker("exec", self.name, "bash", "-c", command, on_output=on_output, output=output)
        )
        disk_full = asyncio.create_task(self._wait_for_full_disk())
        try:
            await asyncio.wait({run, disk_full}, timeout=timeout_seconds, return_when=asyncio.FIRST_COMPLETED)
            exit_code: int | None = None
            stopped_by: Literal["timeout", "disk-limit"] | None = None
            if run.done():
                exit_code = run.result().exit_code
            elif disk_full.done():
                disk_full.result()
                stopped_by = "disk-limit"
            else:
                stopped_by = "timeout"
        finally:
            run.cancel()
            disk_full.cancel()
            await asyncio.wait({run, disk_full})
        return ExecResult(
            exit_code=exit_code,
            stopped_by=stopped_by,
            stdout=output.stdout,
            stderr=output.stderr,
            truncated=output.truncated,
            duration_seconds=time.monotonic() - started,
        )

    async def changes(self) -> FileChanges:
        """Every path that differs from the container's image. Docker itself tells us, from
        outside, so nothing inside the container can change the answer."""
        pieces: list[str] = []
        length = 0

        async def collect(text: str, stream: StreamName) -> None:
            nonlocal length
            length += len(text)
            if stream == "stdout" and length <= MAX_CHANGES_LENGTH:
                pieces.append(text)

        result = await docker("diff", self.name, on_output=collect)
        if result.exit_code != 0:
            raise RuntimeError(f"docker diff failed: {result.output.stderr.strip()}")
        return FileChanges(parse_changes("".join(pieces)), length <= MAX_CHANGES_LENGTH)

    async def look_at(self, path: str, *, max_bytes: int = 5_000_000) -> FileInContainer | None:
        """Reads one path from outside the container, without following a link at its end.

        None if nothing is there. Folders come without their contents.
        """
        process = await asyncio.create_subprocess_exec(
            "docker", "cp", f"{self.name}:{path}", "-",
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            start_new_session=True,
        )  # fmt: skip
        assert process.stdout and process.stderr
        data = b""
        try:
            async with asyncio.timeout(30):
                while len(data) <= max_bytes + 65536 and (chunk := await process.stdout.read(65536)):
                    data += chunk
                    if data[156:157] == b"5":  # tar's sign for a folder: its contents don't matter
                        break
                error = b"" if data else await process.stderr.read(10_000)
        finally:
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(process.pid, signal.SIGKILL)
            await uninterrupted(process.communicate())
        if not data:
            if b"Could not find the file" in error:
                return None
            raise RuntimeError(f"docker cp failed: {error.decode('utf-8', 'replace').strip()}")
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as tar:
            member = tar.next()
            if member is None or member.isdir():
                return FileInContainer("directory")
            if member.issym():
                return FileInContainer("link")
            if not member.isreg():
                return FileInContainer("other")
            if member.size > max_bytes:
                raise RuntimeError(f"{path} in the container is too large to read")
            file = tar.extractfile(member)
            return FileInContainer("file", file.read() if file else b"")

    async def read_tree(self, path: str, *, max_bytes: int = 500_000_000) -> dict[str, FileInContainer]:
        """Everything at and below a path, read from outside like look_at(). Empty if nothing is there.

        The names are relative to the folder that `path` is in.
        """
        with tempfile.TemporaryFile() as archive:
            process = await asyncio.create_subprocess_exec(
                "docker", "cp", f"{self.name}:{path}", "-",
                stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE, start_new_session=True,
            )  # fmt: skip
            assert process.stdout and process.stderr
            try:
                async with asyncio.timeout(120):
                    while chunk := await process.stdout.read(1024 * 1024):
                        archive.write(chunk)
                        if archive.tell() > max_bytes:
                            raise RuntimeError(f"{path} in the container is too large to check")
                    error = await process.stderr.read(10_000)
            finally:
                with contextlib.suppress(ProcessLookupError, PermissionError):
                    os.killpg(process.pid, signal.SIGKILL)
                await uninterrupted(process.communicate())
            if not archive.tell():
                if b"Could not find the file" in error:
                    return {}
                raise RuntimeError(f"docker cp failed: {error.decode('utf-8', 'replace').strip()}")
            archive.seek(0)
            found: dict[str, FileInContainer] = {}
            with tarfile.open(fileobj=archive, mode="r:") as tar:
                for member in tar:
                    file = tar.extractfile(member) if member.isreg() else None
                    if file:
                        entry = FileInContainer("file", file.read())
                    elif member.islnk():
                        # A second name for a file that is in the archive already.
                        entry = found.get(member.linkname, FileInContainer("other"))
                    elif member.issym():
                        entry = FileInContainer("link")
                    else:
                        entry = FileInContainer("directory" if member.isdir() else "other")
                    found[member.name.rstrip("/")] = entry
            return found

    async def dispose(self) -> None:
        if not self._disposed:
            await uninterrupted(_remove_container(self.name))
            self._disposed = True

    async def _wait_for_full_disk(self) -> None:
        """Docker has no disk limit that works everywhere, so check the size instead."""
        while True:
            await asyncio.sleep(DISK_CHECK_SECONDS)
            size = await docker("container", "inspect", "--size", "--format", "{{.SizeRw}}", self.name)
            text = size.output.stdout.strip()
            if text.isdigit() and int(text) > self._limits.disk_mb * 1024 * 1024:
                return


def parse_changes(listing: str) -> tuple[FileChange, ...]:
    """Names may contain line breaks. A name that imitates an entry only adds one, and hides none."""
    changes: list[FileChange] = []
    for line in listing.removesuffix("\n").split("\n") if listing else ():
        match line[:3]:
            case "A /":
                changes.append(FileChange("A", line[2:]))
            case "C /":
                changes.append(FileChange("C", line[2:]))
            case "D /":
                changes.append(FileChange("D", line[2:]))
            case _ if changes:
                changes[-1] = FileChange(changes[-1].kind, f"{changes[-1].path}\n{line}")
    return tuple(changes)


async def _remove_container(name: str) -> None:
    """Removes a container and waits until docker agrees that it is gone."""
    detail = "docker did not answer"
    try:
        async with asyncio.timeout(REMOVE_TIMEOUT_SECONDS):
            while True:
                removed = await docker("rm", "--force", "--volumes", name)
                check = await docker("container", "inspect", "--format", "{{.State.Status}}", name)
                if check.exit_code != 0 and re.search("no such container", check.output.stderr, re.I):
                    return
                detail = (removed.output.stderr or check.output.stderr or check.output.stdout).strip()
                await asyncio.sleep(0.5)
    except TimeoutError:
        raise RuntimeError(
            f"Could not remove container {name}: {detail}\nRemove it yourself with: docker rm -f {name}"
        ) from None


async def remove_expired_containers() -> list[str]:
    """Removes leftovers from runs that were killed. Never touches live runs."""
    listing = await docker_ok(
        "ps", "--all", "--filter", f"label={LABEL}",
        "--format", f'{{{{.Names}}}} {{{{.Label "{EXPIRES_LABEL}"}}}}',
    )  # fmt: skip
    expired = []
    for line in listing.splitlines():
        name, _, expires = line.partition(" ")
        if expires.isdigit() and int(expires) < time.time():
            expired.append(name)
    await asyncio.gather(*(_remove_container(name) for name in expired))
    return expired
