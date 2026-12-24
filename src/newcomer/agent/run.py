"""Tests a repo's README from start to finish."""

import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import Any

from newcomer.agent.log import Step
from newcomer.agent.newcomer import AgentLimits, AgentRun, follow_readme
from newcomer.agent.readme import Readme, parse_readme
from newcomer.agent.reviewer import Review, review_run
from newcomer.agent.verdict import Verdict, code_findings, decide, failing_step
from newcomer.errors import UserError
from newcomer.models.types import ModelError, Provider
from newcomer.repo.archive import FileEntry, tar_stream
from newcomer.repo.snapshot import RepoSnapshot, read_entries, snapshot_repo
from newcomer.sandbox.container import DockerSandbox, create_sandbox, remove_expired_containers
from newcomer.sandbox.image import ensure_image
from newcomer.sandbox.session import ShellSession
from newcomer.sandbox.types import SandboxLimits

README_NAMES = ("readme.md", "readme.markdown", "readme", "readme.txt", "readme.rst")


@dataclass
class TestReport:
    __test__ = False  # not a pytest class

    verdict: Verdict
    run: AgentRun
    review: Review | None
    review_error: str
    replayed: bool | None
    """True if the failure happened again in a new container. None if not tried."""
    seconds: float = 0
    repo: str = ""
    readme: str = ""
    models: dict[str, dict[str, Any]] = field(default_factory=dict)
    """Each agent's model, context window and seed."""
    created_at: str = ""
    notes: list[str] = field(default_factory=list)
    """Things about the copied files, such as uncommitted changes."""


async def test_readme(
    path: str | Path,
    newcomer: Provider,
    reviewer: Provider,
    *,
    sandbox_limits: SandboxLimits,
    agent_limits: AgentLimits,
    log: Callable[[str], None],
) -> TestReport:
    started = time.monotonic()
    snapshot = snapshot_repo(path)
    for warning in snapshot.warnings:
        log(f"Note: {warning}")
    readme = parse_readme(_read_readme(snapshot))
    image = await ensure_image(log)
    for name in await remove_expired_containers():
        log(f"Removed leftover container {name}")
    sandbox_limits = replace(sandbox_limits, lifetime_seconds=int(agent_limits.max_seconds) + 900)

    sandbox = await create_sandbox(image, sandbox_limits)
    try:
        log(f"Container {sandbox.name} started")
        session = await _open(sandbox, snapshot)
        tracked = [file.path for file in snapshot.files]
        run = await follow_readme(readme, session, newcomer, tracked, agent_limits, log)
    finally:
        await sandbox.dispose()

    replayed = None
    failed = failing_step(run)
    if run.claim and run.claim.result == "stuck" and failed:
        log("Repeating the README steps in a new container, without the model")
        sandbox = await create_sandbox(image, sandbox_limits)
        try:
            log(f"Container {sandbox.name} started")
            replayed = await _fails_again(run.steps, failed, await _open(sandbox, snapshot), agent_limits)
        finally:
            await sandbox.dispose()
        log(f"The failure {'happened again' if replayed else 'did not happen again'}")

    review, review_error = None, ""
    if run.claim:
        log("Reviewing the log")
        try:
            review = await review_run(readme, run, code_findings(run, readme, replayed), reviewer)
        except ModelError as error:
            review_error = str(error)
    verdict = decide(run, readme, replayed, review, review_error)
    return TestReport(
        verdict,
        run,
        review,
        review_error,
        replayed,
        time.monotonic() - started,
        snapshot.root.name,
        readme.text,
        {"newcomer": newcomer.settings, "reviewer": reviewer.settings},
        datetime.now().astimezone().isoformat(" ", "seconds"),
        snapshot.warnings,
    )


test_readme.__test__ = False  # type: ignore[attr-defined]


async def _open(sandbox: DockerSandbox, snapshot: RepoSnapshot) -> ShellSession:
    await sandbox.copy_in(tar_stream(read_entries(snapshot)))
    session = ShellSession(sandbox)
    await session.prepare_repo()
    return session


async def _fails_again(steps: list[Step], failed: Step, session: ShellSession, limits: AgentLimits) -> bool:
    for step in steps:
        if step.refused or (
            step.decision.kind == "look" and step is not failed and not step.input.startswith("cd ")
        ):
            continue
        if step.tool == "check_url":
            response = await session.request(step.input, wait_seconds=15)
            fails = response.status is None or response.status >= 400
        elif step.tool == "start_background_process":
            fails = not await session.is_running(await session.start(step.input, step.number))
        else:
            result = await session.run(step.input, timeout_seconds=limits.command_seconds)
            fails = result.exit_code not in (0, None)
        if step is failed:
            return fails
    return False


def _read_readme(snapshot: RepoSnapshot) -> str:
    """Only the README in the root folder is used."""
    by_name = {file.path.lower(): file for file in snapshot.files if file.kind == "file"}
    chosen = next((by_name[name] for name in README_NAMES if name in by_name), None)
    if chosen is None:
        raise UserError(f"{snapshot.root} has no README that is tracked by git.")
    entry = next(iter(read_entries(replace(snapshot, files=[chosen]))))
    assert isinstance(entry, FileEntry)
    text = entry.content.decode("utf-8", "replace")
    if not text.strip():
        raise UserError(f"{chosen.path} is empty.")
    return text


__all__ = ["Readme", "TestReport", "test_readme"]
