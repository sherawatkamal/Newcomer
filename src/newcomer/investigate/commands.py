"""Runs commands in one container for an investigation, and saves each of them as it happens."""

import json
import shlex
from collections.abc import Callable
from typing import Any, Literal

from newcomer.investigate.schemas import (
    Environment,
    Execution,
    Record,
    RepoProfile,
    ReproductionSpec,
)
from newcomer.investigate.store import EventStore
from newcomer.sandbox.container import DockerSandbox
from newcomer.sandbox.session import REPO_DIR, ShellSession

Role = Literal["setup", "target", "regression", "acceptance", "intervention", "observation"]


class Recorder:
    """The events of one investigation."""

    def __init__(self, store: EventStore, investigation_id: str) -> None:
        self.store, self.id = store, investigation_id

    def record(self, kind: str, **data: Any) -> None:
        plain = {k: v.model_dump(mode="json") if isinstance(v, Record) else v for k, v in data.items()}
        self.store.append(self.id, kind, plain)


class ContainerCommands:
    """`owner` says in every event whose command it was: {"run": 1}, {"experiment": "exp1"} or
    {"repair": "fix1"}."""

    def __init__(
        self,
        sandbox: DockerSandbox,
        contract: ReproductionSpec,
        recorder: Recorder,
        *,
        owner: dict[str, Any],
        prefix: str,
        memory_mb: int,
        log: Callable[[str], None],
    ) -> None:
        self.sandbox, self.contract, self.recorder = sandbox, contract, recorder
        self.owner, self.prefix, self.memory_mb, self.log = owner, prefix, memory_mb, log
        self.session = ShellSession(sandbox)
        self.executions: list[Execution] = []

    async def run(
        self, role: Role, command: str, *, timeout_seconds: float | None = None
    ) -> tuple[Execution, str]:
        """Returns the output as it was saved. The contract's time limit applies unless another is given."""
        limit = timeout_seconds or self.contract.timeout_seconds
        number = "" if role in ("target", "observation") else str(len(self.executions) + 1)
        identifier = f"{self.prefix}-{role}{number}"
        self.recorder.record("command_started", **self.owner, execution_id=identifier, command=command)
        self.log(command)
        await self.enter_folder()
        # Stopping a quiet server early would change the failure.
        result = await self.session.run(command, timeout_seconds=limit, stop_servers=False)
        if result.exit_code != 0:
            await self._check_container()
        output = self.recorder.store.save_output(self.recorder.id, identifier, result.output)
        execution = Execution(
            id=identifier,
            role=role,
            command=command,
            exit_code=result.exit_code,
            timed_out=result.exit_code is None,
            truncated=result.truncated,
            lines=output.count("\n") + 1 if output else 0,
            seconds=round(result.seconds, 2),
        )
        self.executions.append(execution)
        self.recorder.record("command_finished", **self.owner, execution=execution)
        return execution, output

    async def _check_container(self) -> None:
        """Without this, a container that stopped looks like a command that failed with code 137."""
        answer = await self.sandbox.exec("echo here", timeout_seconds=20)
        if answer.stdout.strip() != "here":
            raise RuntimeError("the container stopped while a command was running")

    async def enter_folder(self) -> None:
        """Every command starts in the same folder. Variables and virtualenvs carry over."""
        folder = shlex.quote(f"{REPO_DIR}/{self.contract.folder}")
        await self.session.run(f"cd {folder}", timeout_seconds=30)

    async def out_of_memory(self) -> str:
        events = await self.sandbox.exec("cat /sys/fs/cgroup/memory.events", timeout_seconds=20)
        killed = dict(line.split() for line in events.stdout.splitlines() if len(line.split()) == 2)
        if killed.get("oom_kill", "0") == "0":
            return ""
        return f"something was stopped because the container has only {self.memory_mb} MB"

    async def environment(self, profile: RepoProfile, image_id: str) -> Environment:
        await self.enter_folder()
        environment = await read_environment(self.session, profile, image_id)
        self.recorder.record("environment_recorded", **self.owner, environment=environment)
        return environment


async def read_environment(session: ShellSession, profile: RepoProfile, image_id: str) -> Environment:
    """Asks the container itself. The repo's code ran there, so this is a record and not a proof."""

    async def ask(command: str) -> str:
        result = await session.run(command, timeout_seconds=60)
        return result.output.strip() if result.exit_code == 0 else ""

    unknown = []
    system = await ask('. /etc/os-release && echo "$PRETTY_NAME, $(uname -m)"')
    runtimes: dict[str, str] = {}
    packages: dict[str, dict[str, str]] = {}
    for language in profile.languages or ("python", "node"):
        program = "python" if language == "python" else "node"
        if version := await ask(f"{program} --version"):
            runtimes[language] = version.removeprefix("Python ").removeprefix("v")
        else:
            unknown.append(f"{language} version")
        # From / so that a file in the repo, such as pip.py, isn't used by mistake.
        listing = (
            "(cd / && python -m pip list --format=json --disable-pip-version-check 2>/dev/null)"
            if language == "python"
            else "npm ls --json --depth=0 2>/dev/null; true"  # fails if a package is missing
        )
        installed = _packages(await ask(listing))
        if installed is None:
            unknown.append(f"{language} packages")
        else:
            packages[language] = installed
    return Environment(
        base_image_id=image_id, system=system, runtimes=runtimes, packages=packages, unknown=tuple(unknown)
    )


def _packages(text: str) -> dict[str, str] | None:
    """Reads the lists of pip and npm."""
    try:
        data = json.loads(text)
        if isinstance(data, list):
            return {str(item["name"]): str(item["version"]) for item in data}
        listed = data.get("dependencies", {})
        return {str(name): str(item["version"]) for name, item in listed.items() if "version" in item}
    except (ValueError, KeyError, TypeError, AttributeError):
        return None
