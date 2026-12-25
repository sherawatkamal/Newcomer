"""The records of an investigation. None of them can be changed once made."""

import hashlib
import json
import posixpath
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue, field_validator


class Record(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


# --- What the repo says about itself ---

Basis = Literal["declared", "inferred", "unknown"]
"""declared: a file says so. inferred: our conclusion. unknown: we looked, and can't tell."""


class Finding(Record):
    topic: Literal[
        "language", "runtime", "dependency", "locked_version", "lockfile", "package_manager",
        "script", "test_runner", "environment_variable", "manifest",
    ]  # fmt: skip
    name: str
    value: str = ""
    basis: Basis
    source: str = ""
    """The file it comes from, relative to the project folder."""
    line: int | None = None
    note: str = ""


class RepoProfile(Record):
    folder: str
    languages: tuple[Literal["python", "node"], ...]
    findings: tuple[Finding, ...]
    setup: tuple[str, ...] | None
    """Commands we would use to set the project up. None if we can't tell."""
    setup_note: str = ""
    regression: tuple[str, ...] = ()

    def about(self, topic: str) -> list[Finding]:
        return [finding for finding in self.findings if finding.topic == topic]


# --- The contract ---


class ReproductionSpec(Record):
    """What counts as the failure, and later as its repair. Fixed before anything runs."""

    setup: tuple[str, ...]
    command: str
    expected_error: str = ""
    regression: tuple[str, ...] = ()
    folder: str = "."
    """Where every command starts, relative to the root of the repo."""
    timeout_seconds: float = Field(gt=0)
    """For each command."""

    @field_validator("setup", "regression")
    @classmethod
    def _no_empty_commands(cls, commands: tuple[str, ...]) -> tuple[str, ...]:
        for command in commands:
            cls._usable(command)
        return commands

    @field_validator("command")
    @classmethod
    def _usable(cls, command: str) -> str:
        if not command.strip() or "\0" in command:
            raise ValueError("a command must not be empty")
        return command

    @field_validator("folder")
    @classmethod
    def _inside_the_repo(cls, folder: str) -> str:
        folder = posixpath.normpath(folder)
        if folder.startswith(("/", "..")) or "\0" in folder:
            raise ValueError("the folder must be inside the repo")
        return folder

    @property
    def sha256(self) -> str:
        text = json.dumps(self.model_dump(mode="json"), sort_keys=True)
        return hashlib.sha256(text.encode()).hexdigest()


# --- Evidence ---


class EvidenceRef(Record):
    """Lines of a saved output. Line numbers start at 1."""

    execution_id: str
    first_line: int
    last_line: int
    text: str
    """Copied by our code. Shortened if long; the saved output has everything."""


class Execution(Record):
    """One command, run once."""

    id: str
    role: Literal["setup", "target"]
    command: str
    exit_code: int | None
    """None if it was stopped because it took too long."""
    timed_out: bool
    truncated: bool
    lines: int
    seconds: float


class Environment(Record):
    """What was really there, read inside the container."""

    base_image_id: str
    system: str = ""
    runtimes: dict[str, str] = {}
    packages: dict[str, dict[str, str]] = {}
    """For each language, the installed packages and their versions."""
    unknown: tuple[str, ...] = ()
    """What could not be read."""


class Location(Record):
    path: str
    line: int
    function: str = ""


class Failure(Record):
    """One thing that went wrong: a test, or the program itself."""

    test: str = ""
    """Empty if it isn't a test."""
    error_type: str = ""
    message: str = ""
    """With values that change from run to run replaced. This is what is compared."""
    raw_message: str = ""
    location: Location | None = None
    """The last place in the project's own code."""
    evidence: EvidenceRef


class Fingerprint(Record):
    execution_id: str
    kind: Literal[
        "pytest", "unittest", "node_test", "python_error", "node_error", "npm_error",
        "command_not_found", "timeout", "unrecognized",
    ]  # fmt: skip
    exit_code: int | None
    failures: tuple[Failure, ...]
    truncated: bool = False
    output: tuple[str, ...] | None = None
    """For an unrecognized failure: the whole output, normalized. None if it is too long to compare."""

    @property
    def signature(self) -> str:
        """A short name for lists and logs. Never use it to decide whether failures are the same."""
        parts = [(f.test, f.error_type, f.message) for f in self.failures]
        return hashlib.sha256(json.dumps([self.kind, self.exit_code, parts]).encode()).hexdigest()[:12]


class Difference(Record):
    what: str
    first: str
    second: str
    weight: Literal["different", "uncertain"]


class Comparison(Record):
    result: Literal["same", "different", "uncertain"]
    reason: str
    differences: tuple[Difference, ...] = ()


class ExpectedMatch(Record):
    """Where the error text that the user expects was found."""

    found: Literal["in_failure", "in_output", "absent"]
    evidence: EvidenceRef | None = None


# --- Runs and the result ---

RunStatus = Literal[
    "failed", "passed", "timed_out", "setup_failed", "setup_timed_out",
    "unavailable", "resource_limit", "container_error", "unfinished",
]  # fmt: skip


class Run(Record):
    """One reproduction in a container of its own."""

    number: int
    container: str = ""
    status: RunStatus
    detail: str = ""
    executions: tuple[Execution, ...] = ()
    environment: Environment | None = None
    fingerprint: Fingerprint | None = None
    expected: ExpectedMatch | None = None


Outcome = Literal[
    "reproduced", "not_reproduced", "different_failure", "setup_failed", "unstable",
    "timed_out", "blocked", "inconclusive", "error", "cancelled",
]  # fmt: skip


class Conclusion(Record):
    outcome: Outcome
    reason: str
    limits: tuple[str, ...] = ()
    """What this result does not show."""


class Event(Record):
    investigation_id: str
    seq: int
    at: datetime
    type: str
    data: dict[str, JsonValue]


class Investigation(Record):
    """Put together from the events, also when the investigation never finished."""

    id: str
    created_at: datetime
    repo: str
    snapshot_sha256: str
    notes: tuple[str, ...] = ()
    profile: RepoProfile | None = None
    contract: ReproductionSpec | None = None
    contract_sha256: str = ""
    given: tuple[str, ...] = ()
    """The parts of the contract that the user gave. The others are ours."""
    runs: tuple[Run, ...] = ()
    comparison: Comparison | None = None
    conclusion: Conclusion | None = None
    """None if it is still running, or was killed."""
