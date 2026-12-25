import asyncio
import re
import secrets
import time
from collections.abc import Iterable
from typing import Literal

from newcomer.errors import UserError
from newcomer.sandbox.docker_cli import Output, docker, docker_ok, uninterrupted
from newcomer.sandbox.firewall import block_private_networks
from newcomer.sandbox.types import ExecResult, OutputHandler, SandboxLimits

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


async def create_sandbox(image: str, limits: SandboxLimits) -> "DockerSandbox":
    memory_mb = fit_memory(limits.memory_mb, await docker_memory())
    # We choose the name, so the container can be removed even if creating it
    # fails halfway and docker never tells us its id.
    sandbox = DockerSandbox(f"newcomer-{secrets.token_hex(6)}", limits)
    expires = int(time.time()) + limits.lifetime_seconds
    options = [
        "--detach", "--rm", "--init", "--pull", "never",
        "--name", sandbox.name,
        "--label", f"{LABEL}=1",
        "--label", f"{EXPIRES_LABEL}={expires}",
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
        await block_private_networks(sandbox.name)
    except BaseException:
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

    async def write_file(self, path: str, content: str) -> None:
        script = 'mkdir -p "$(dirname "$1")" && cat > "$1"'
        await docker_ok(
            "exec", "--interactive", self.name, "bash", "-c", script, "write", path,
            stdin=[content.encode("utf-8", "replace")],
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
