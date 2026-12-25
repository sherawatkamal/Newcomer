"""What the browser may ask for. All of it is untrusted until it was checked here."""

import re
from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from newcomer.errors import UserError
from newcomer.investigate.profile import profile_repo
from newcomer.investigate.reproduce import Request
from newcomer.investigate.schemas import (
    AgentBudget,
    ExperimentBudget,
    RepairBudget,
    ReproductionSpec,
)
from newcomer.redact import safe
from newcomer.repo.frozen import freeze_repo
from newcomer.sandbox.types import SandboxLimits

Mode = Literal["reproduce", "diagnose", "repair"]
Command = Annotated[str, Field(min_length=1, max_length=10_000)]
Commands = Annotated[tuple[Command, ...], Field(max_length=20)]

_EXPERIMENTS, _AGENT, _REPAIR, _SANDBOX = ExperimentBudget(), AgentBudget(), RepairBudget(), SandboxLimits()


class Input(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Repository(Input):
    path: str = Field(min_length=1, max_length=4096)
    folder: str = Field(default=".", min_length=1, max_length=1000)

    @field_validator("path")
    @classmethod
    def _absolute(cls, path: str) -> str:
        path = path.strip()
        if re.search(r"[\x00-\x1f\x7f]", path):
            raise ValueError("the path contains control characters")
        if path == "~" or path.startswith("~/"):
            path = str(Path.home() / path[2:])
        if not path.startswith("/"):
            raise ValueError("give the full path, starting with / or ~/")
        return path


class Budgets(Input):
    """The same limits as on the command line, with an upper bound for each."""

    max_experiments: int = Field(default=_EXPERIMENTS.max_experiments, ge=1, le=50)
    max_observations: int = Field(default=_EXPERIMENTS.max_observations, ge=1, le=50)
    experiment_seconds: float = Field(default=_EXPERIMENTS.command_seconds, ge=5, le=3600)
    max_minutes: float = Field(default=_EXPERIMENTS.total_seconds / 60, ge=1, le=240)
    max_rounds: int = Field(default=_AGENT.max_rounds, ge=1, le=30)
    max_tokens: int = Field(default=_AGENT.max_tokens, ge=10_000, le=5_000_000)
    max_repairs: int = Field(default=_REPAIR.max_attempts, ge=1, le=10)
    at_once: int = Field(default=2, ge=1, le=4)
    cpus: float = Field(default=_SANDBOX.cpus, ge=0.5, le=32)
    memory_mb: int | None = Field(default=None, ge=256, le=262_144)
    disk_mb: int = Field(default=_SANDBOX.disk_mb, ge=512, le=262_144)

    def experiments(self) -> ExperimentBudget:
        return ExperimentBudget(
            max_experiments=self.max_experiments,
            max_observations=self.max_observations,
            command_seconds=self.experiment_seconds,
            total_seconds=self.max_minutes * 60,
        )

    def agent(self) -> AgentBudget:
        return AgentBudget(max_rounds=self.max_rounds, max_tokens=self.max_tokens)

    def repair(self) -> RepairBudget:
        return RepairBudget(
            max_attempts=self.max_repairs, total_seconds=self.max_minutes * 60, max_tokens=self.max_tokens
        )

    def sandbox(self) -> SandboxLimits:
        return SandboxLimits(cpus=self.cpus, memory_mb=self.memory_mb, disk_mb=self.disk_mb)


class NewInvestigation(Repository):
    """The commands run only in containers. There is no field for anything that runs on this computer."""

    mode: Mode
    command: Command
    setup: Commands | None = None
    """None: found in the project's files."""
    expected_error: str = Field(default="", max_length=10_000)
    regression: Commands | None = None
    acceptance: Commands = ()
    timeout_seconds: float = Field(default=300, ge=1, le=7200)
    model: str | None = Field(default=None, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,199}$")
    budgets: Budgets = Budgets()

    @model_validator(mode="after")
    def _fits_together(self) -> Self:
        if self.mode != "reproduce" and not self.model:
            raise ValueError("choose a model, or only reproduce the failure")
        # The engine's own rules, applied before anything starts.
        ReproductionSpec(
            setup=self.setup or (),
            command=self.command,
            regression=self.regression or (),
            acceptance=self.acceptance,
            folder=self.folder,
            timeout_seconds=self.timeout_seconds,
        )
        return self

    def contract(self) -> Request:
        return Request(
            command=self.command,
            setup=self.setup,
            expected_error=self.expected_error,
            regression=self.regression,
            acceptance=self.acceptance,
            folder=str(Path(self.folder)),
            timeout_seconds=self.timeout_seconds,
        )


class RepositoryReport(BaseModel):
    """What was found in the project's files. No contents of files."""

    name: str
    files: int
    warnings: tuple[str, ...]
    languages: tuple[str, ...]
    setup: tuple[str, ...] | None
    setup_note: str
    regression: tuple[str, ...]


def check_repository(asked: Repository) -> RepositoryReport:
    """Reads the repo like an investigation does, so what is refused there is refused here."""
    with freeze_repo(asked.path) as repo:
        folder = str(Path(asked.folder))
        if folder != "." and not any(file.path.startswith(f"{folder}/") for file in repo.files):
            raise UserError(f"{repo.root} has no tracked files in {folder}.")
        profile = profile_repo(repo, folder)
        found = RepositoryReport(
            name=repo.root.name,
            files=len(repo.files),
            warnings=repo.warnings,
            languages=profile.languages,
            setup=profile.setup,
            setup_note=profile.setup_note,
            regression=profile.regression,
        )
    return RepositoryReport.model_validate(safe(found.model_dump()))
