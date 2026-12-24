import asyncio
import re
import secrets
import time
from collections.abc import Iterable
from typing import Literal

from newcomer.sandbox.docker_cli import Output, docker, docker_ok, uninterrupted
from newcomer.sandbox.types import ExecResult, OutputHandler, SandboxLimits

LABEL = "dev.newcomer.sandbox"
EXPIRES_LABEL = "dev.newcomer.expires"
DISK_CHECK_SECONDS = 3
CREATE_TIMEOUT_SECONDS = 60
REMOVE_TIMEOUT_SECONDS = 30

CAPABILITIES = ("CHOWN", "DAC_OVERRIDE", "FOWNER", "SETGID", "SETUID")
"""What apt needs to unpack packages and switch to its own user."""

PROXY_VARIABLES = ("HTTP_PROXY", "HTTPS_PROXY", "FTP_PROXY", "NO_PROXY", "ALL_PROXY")
"""Docker copies these from the host's config unless they are set."""


async def create_sandbox(image: str, limits: SandboxLimits) -> "DockerSandbox":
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
        "--memory", f"{limits.memory_mb}m",
        "--memory-swap", f"{limits.memory_mb}m",  # same as memory: no swap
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
    except BaseException:
        await sandbox.dispose()
        raise
    return sandbox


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
