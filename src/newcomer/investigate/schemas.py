"""The records of an investigation. None of them can be changed once made."""

import hashlib
import json
import posixpath
import re
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue, field_validator, model_validator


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
    role: Literal["setup", "target", "intervention", "observation"]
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


# --- Hypotheses and experiments ---
#
# Whoever proposes (a person now, a model later) fills in Hypothesis and Proposal. Neither has
# a field for a status, a result, the failing command or a limit: those are ours.

Identifier = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,40}$")]
Text = Annotated[str, Field(min_length=1, max_length=2000)]

HypothesisStatus = Literal["proposed", "supported", "refuted", "intervention_validated", "repair_verified"]
"""See the table in the plan. Only the verifier (stage 3) may give repair_verified."""


class Hypothesis(Record):
    id: Identifier
    statement: Text
    category: Literal["dependency", "runtime", "configuration", "application", "environment", "other"]
    based_on: tuple[str, ...] = ()
    """Ids of saved command outputs, such as "run1-target"."""


class Edit(Record):
    """Replaces text that occurs exactly once in a file that git tracks."""

    kind: Literal["edit"] = "edit"
    path: str
    """Relative to the root of the repo."""
    old: str = Field(min_length=1, max_length=50_000)
    new: str = Field(max_length=50_000)

    @field_validator("path")
    @classmethod
    def _inside_the_repo(cls, path: str) -> str:
        if not path or path.startswith("/") or re.search(r"[\x00-\x1f\\]", path):
            raise ValueError("the path must be relative to the repo")
        if path != posixpath.normpath(path) or path.split("/")[0] in ("..", ".", ".git"):
            raise ValueError("the path must be a plain path inside the repo")
        return path

    @model_validator(mode="after")
    def _changes_something(self) -> "Edit":
        if self.old == self.new:
            raise ValueError("the edit changes nothing")
        return self


class SetVariable(Record):
    kind: Literal["variable"] = "variable"
    name: str = Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,99}$")
    value: str = Field(max_length=5000, pattern=r"^[^\x00-\x1f]*$")


class SetPackage(Record):
    """Installs one exact version."""

    kind: Literal["package"] = "package"
    language: Literal["python", "node"]
    name: str = Field(pattern=r"^(@[a-z0-9][a-z0-9._-]*/)?[A-Za-z0-9][A-Za-z0-9._-]{0,200}$")
    version: str = Field(pattern=r"^[0-9][0-9A-Za-z.+!-]{0,63}$")


class SetRuntime(Record):
    kind: Literal["runtime"] = "runtime"
    language: Literal["python", "node"]
    version: str = Field(pattern=r"^[0-9]+(\.[0-9]+){0,2}$")


Change = Annotated[Edit | SetVariable | SetPackage | SetRuntime, Field(discriminator="kind")]


class Observe(Record):
    """Looks, and changes nothing. The command is free, so it never proves a cause."""

    kind: Literal["observe"] = "observe"
    command: str = Field(min_length=1, max_length=10_000, pattern=r"^[^\x00]*\S[^\x00]*$")


class Intervene(Record):
    """Changes something. We then run the failing command of the contract ourselves."""

    kind: Literal["intervene"] = "intervene"
    changes: tuple[Change, ...] = Field(min_length=1, max_length=10)


class TargetExpectation(Record):
    """What the failing command should do after the change."""

    kind: Literal["target"] = "target"
    result: Literal["passes", "original_failure", "different_failure"]
    error: str = ""
    """With different_failure: part of the new error."""

    @model_validator(mode="after")
    def _error_fits(self) -> "TargetExpectation":
        if self.error and self.result != "different_failure":
            raise ValueError("error is only for different_failure")
        return self


class OutputExpectation(Record):
    """What an observation should show. Everything given must hold."""

    kind: Literal["output"] = "output"
    contains: str = ""
    lacks: str = ""
    exit_code: int | None = None

    @model_validator(mode="after")
    def _says_something(self) -> "OutputExpectation":
        if not self.contains and not self.lacks and self.exit_code is None:
            raise ValueError("an expectation must say what is expected")
        return self


Expectation = Annotated[TargetExpectation | OutputExpectation, Field(discriminator="kind")]


class Proposal(Record):
    """An experiment as it is proposed, with its prediction."""

    hypothesis_id: Identifier
    action: Annotated[Observe | Intervene, Field(discriminator="kind")]
    expectation: Expectation

    @model_validator(mode="after")
    def _expectation_fits(self) -> "Proposal":
        if (self.action.kind == "intervene") != (self.expectation.kind == "target"):
            raise ValueError("an intervention predicts the target, and an observation predicts output")
        return self


class ExperimentPlan(Record):
    """Hypotheses and experiments written by hand."""

    hypotheses: tuple[Hypothesis, ...] = Field(min_length=1)
    experiments: tuple[Proposal, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def _ids_fit(self) -> "ExperimentPlan":
        ids = [hypothesis.id for hypothesis in self.hypotheses]
        if len(set(ids)) != len(ids):
            raise ValueError("two hypotheses have the same id")
        for proposal in self.experiments:
            if proposal.hypothesis_id not in ids:
                raise ValueError(f"there is no hypothesis {proposal.hypothesis_id}")
        return self


class ExperimentBudget(Record):
    max_experiments: int = Field(default=12, gt=0)
    command_seconds: float = Field(default=300, gt=0)
    """For each observation or change. The contract's own commands keep the contract's limit."""
    total_seconds: float = Field(default=1800, gt=0)
    """For everything after the reproduction, preparing included."""


class Experiment(Record):
    """A proposal, and what it will run on. Saved before anything of it runs."""

    id: Identifier
    proposal: Proposal
    snapshot_sha256: str
    prepared_image_id: str
    contract_sha256: str
    budget: ExperimentBudget


class Evidence(Record):
    """One thing that our code observed."""

    source: Literal["target", "observation", "files"]
    summary: str
    ref: EvidenceRef | None = None


class Violation(Record):
    when: Literal["proposal", "before_target", "after_target"]
    path: str = ""
    reason: str


ExperimentOutcome = Literal[
    "target_passes", "original_failure", "different_failure", "observed",
    "insufficient_evidence", "not_applied", "timed_out", "resource_limit",
    "invalid", "infrastructure_error", "budget_exhausted", "duplicate", "cancelled",
]  # fmt: skip

Prediction = Literal["met", "contradicted", "undecided"]


class Timing(Record):
    queued_at: datetime
    started_at: datetime | None = None
    """When it got its slot. None if it never did."""
    finished_at: datetime
    queue_seconds: float
    run_seconds: float
    """From getting the slot until the result, starting the container included."""


class ExperimentResult(Record):
    experiment_id: Identifier
    hypothesis_id: Identifier
    outcome: ExperimentOutcome
    prediction: Prediction
    reason: str
    evidence: tuple[Evidence, ...] = ()
    fingerprint: Fingerprint | None = None
    comparison: Comparison | None = None
    """The original failure and the one seen now."""
    violations: tuple[Violation, ...] = ()
    changed_files: tuple[str, ...] = ()
    """In the repo, declared or not, as Docker lists them."""
    timing: Timing
    duplicate_of: str = ""
    limits: tuple[str, ...] = ()


class ExperimentState(Record):
    """What is known about one experiment. Without a result, it never finished."""

    experiment: Experiment
    container: str = ""
    applied: tuple[str, ...] = ()
    executions: tuple[Execution, ...] = ()
    environment: Environment | None = None
    result: ExperimentResult | None = None


class HypothesisState(Record):
    hypothesis: Hypothesis
    status: HypothesisStatus = "proposed"
    reason: str = ""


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
    prepared_image_id: str = ""
    control: Fingerprint | None = None
    """The failing command, run once more in the prepared image without any change."""
    hypotheses: tuple[HypothesisState, ...] = ()
    experiments: tuple[ExperimentState, ...] = ()
    experiments_note: str = ""
    """Why the experiments stopped early, if they did."""
    conclusion: Conclusion | None = None
    """None if it is still running, or was killed."""
