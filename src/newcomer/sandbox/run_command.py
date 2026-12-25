from collections.abc import Callable
from pathlib import Path

from newcomer.repo.archive import tar_stream
from newcomer.repo.snapshot import read_entries, snapshot_repo
from newcomer.sandbox.container import create_sandbox
from newcomer.sandbox.image import ensure_image
from newcomer.sandbox.prepared import remove_leftovers
from newcomer.sandbox.types import ExecResult, OutputHandler, SandboxLimits


async def run_command_in_sandbox(
    path: str | Path,
    command: str,
    *,
    limits: SandboxLimits,
    timeout_seconds: float,
    log: Callable[[str], None],
    on_output: OutputHandler | None = None,
) -> ExecResult:
    """Copies a repo into a fresh container, runs one command, and cleans up."""
    snapshot = snapshot_repo(path)
    for warning in snapshot.warnings:
        log(f"Note: {warning}")

    image = await ensure_image(log)
    for leftover in await remove_leftovers():
        log(f"Removed leftover {leftover}")

    sandbox = await create_sandbox(image, limits)
    try:
        log(f"Container {sandbox.name} started")
        await sandbox.copy_in(tar_stream(read_entries(snapshot)))
        log(f"Copied {len(snapshot.files)} tracked files")
        return await sandbox.exec(command, timeout_seconds=timeout_seconds, on_output=on_output)
    finally:
        await sandbox.dispose()
        log(f"Container {sandbox.name} removed")
