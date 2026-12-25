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
    acceptance: tuple[str, ...] = ()
    """Checks of the behavior that the user expects. Each must succeed with a repair, also if it failed
    before. Only the user can give them, and no agent sees them before one has rejected a repair."""
    folder: str = "."
    """Where every command starts, relative to the root of the repo."""
    timeout_seconds: float = Field(gt=0)
    """For each command."""

    @field_validator("setup", "regression", "acceptance")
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
        fields = self.model_dump(mode="json")
        if not self.acceptance:
            del fields["acceptance"]  # so that contracts from before it existed keep their hash
        return hashlib.sha256(json.dumps(fields, sort_keys=True).encode()).hexdigest()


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
    role: Literal["setup", "target", "regression", "acceptance", "intervention", "observation"]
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

HypothesisStatus = Literal[
    "proposed",
    "supported",
    "weakened",
    "refuted",
    "intervention_validated",
    "target_resolved",
    "repair_verified",
]
"""See the table in the plan. Only the verifier (verify.py) may give target_resolved or
repair_verified. Nothing gives refuted any more: it is here for older investigations."""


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
    changes: tuple[Change, ...] = Field(default=(), max_length=10)
    """Made first, to see what an earlier experiment's changes do. The command itself still only looks."""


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
    builds_on: Identifier | None = None
    """The experiment whose changes were taken over. They are all in `action`, so nothing is hidden."""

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
            if proposal.builds_on:
                raise ValueError("builds_on is not for files: write down all changes")
        return self


class ExperimentBudget(Record):
    max_experiments: int = Field(default=12, gt=0)
    """Those that change something."""
    max_observations: int = Field(default=8, gt=0)
    """Those that only look. They have their own limit, so that looking can't use up the changes."""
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
    when: Literal["proposal", "patch", "before_target", "after_target"]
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
    abandoned: str = ""
    """Why whoever proposed it gave it up. This says nothing about its status."""


# --- What the agent concludes ---


class DiagnosisClaim(Record):
    """What the model says at the end. It has no field for the outcome."""

    conclusion: Literal["diagnosis", "no_diagnosis", "blocked"]
    hypothesis_id: Identifier | None = None
    explanation: Text
    evidence: tuple[str, ...] = ()
    """Ids of experiments and saved outputs."""
    unavailable: str = ""
    """With blocked: what is missing, as the output names it."""


DiagnosisOutcome = Literal[
    "intervention_validated", "evidence_supported", "inconclusive", "blocked",
    "budget_exhausted", "cancelled", "error",
]  # fmt: skip


class Diagnosis(Record):
    outcome: DiagnosisOutcome
    """Ours, from the experiments."""
    reason: str
    claim: DiagnosisClaim | None = None
    """The model's own words. None if it never made a claim that we accepted."""


class AgentBudget(Record):
    max_rounds: int = Field(default=6, gt=0)
    """Rounds that change something. Experiments of one round run at the same time. Those that only look
    cost no round."""
    max_turns: int = Field(default=30, gt=0)
    """Replies of the model."""
    max_tool_calls: int = Field(default=60, gt=0)
    max_tokens: int = Field(default=250_000, gt=0)
    """Read and written, all requests together."""


class AgentUsage(Record):
    model: dict[str, JsonValue] = {}
    turns: int = 0
    retries: int = 0
    """Requests that were sent again because the model server failed. They count as replies in the limit.
    What the failed ones cost is unknown, because the server doesn't say."""
    tool_calls: int = 0
    rounds: int = 0
    interventions: int = 0
    """Experiments that ran and changed something. Records from before stage 5.1 don't have these."""
    observations: int = 0
    repeated: int = 0
    """Experiments that shared the run of an earlier one, so nothing ran."""
    files_read: int = 0
    refused_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    shortened: int = 0
    """Tool replies that were cut, or removed later to make room in the context."""
    model_seconds: float = 0
    seconds: float = 0


# --- Repairs and their verification ---
#
# As with experiments, whoever proposes fills in RepairProposal, which has no field for a patch, a
# command, a result or a verdict.


class RepairProposal(Record):
    explanation: Text
    hypothesis_id: Identifier | None = None
    edits: tuple[Edit, ...] = Field(min_length=1, max_length=20)


class RepairPlan(Record):
    """Repairs written by hand. Each is verified alone."""

    repairs: tuple[RepairProposal, ...] = Field(min_length=1, max_length=10)


CandidateSource = Literal["given", "experiment", "model"]
"""given: written by hand. experiment: the edits of an experiment, unchanged."""


class RepairCandidate(Record):
    """A proposal, tied to the files and the contract it is for. Saved before anything of it runs."""

    id: Identifier
    proposal: RepairProposal
    snapshot_sha256: str
    contract_sha256: str
    source: CandidateSource = "given"
    based_on: str = ""
    """The experiment behind it."""


class RepairBudget(Record):
    max_attempts: int = Field(default=3, gt=0)
    """Patches that are verified, whoever wrote them."""
    max_turns: int = Field(default=20, gt=0)
    """Replies of the model."""
    max_tool_calls: int = Field(default=40, gt=0)
    max_tokens: int = Field(default=250_000, gt=0)
    total_seconds: float = Field(default=1800, gt=0)
    """For the model and all verifications."""


RepairEnd = Literal[
    "verified", "target_resolved", "not_repaired", "not_started", "budget_exhausted", "cancelled", "error",
]  # fmt: skip


class RepairOutcome(Record):
    """How the autonomous repair ended. Ours, from the verdicts."""

    outcome: RepairEnd
    """target_resolved: the failure is gone, but it wasn't shown in full that nothing else broke."""
    reason: str
    candidate_id: str = ""
    """The accepted candidate."""
    attempts: int = 0


class Patch(Record):
    """What Git made of a candidate's edits. The file itself is saved exactly, and not redacted."""

    sha256: str
    file: str
    """Its name in the patches folder next to the database."""
    files: tuple[str, ...]
    lines: int
    """Added and removed."""
    seems_secret: bool = False


class SuiteTest(Record):
    name: str
    outcome: Literal["passed", "failed", "skipped", "could_not_run"]
    whole_file: bool = False
    """Stands for a file of tests that couldn't be loaded, not for one test."""


class SuiteCounts(Record):
    passed: int = 0
    failed: int = 0
    skipped: int = 0
    could_not_run: int = 0


class SuiteRun(Record):
    """What one of the contract's commands did, test by test if its runner tells us."""

    command: str
    execution_id: str
    exit_code: int | None
    level: Literal["tests", "counts", "exit_code"]
    """How much is known: every test by name, only numbers, or nothing but the exit code."""
    counts: SuiteCounts = SuiteCounts()
    tests: tuple[SuiteTest, ...] = ()
    """With "counts", only failing tests, as far as the output names them."""
    problem: str = ""
    """Why it can't be used, such as too little memory."""
    names_missing: str = ""
    """Why the tests can't be told apart, although the runner names them."""


class SuiteComparison(Record):
    """The same command, without and with the patch."""

    command: str
    before: SuiteRun
    after: SuiteRun
    result: Literal["kept", "regressed", "unclear", "nothing_to_keep", "unproven"]
    """kept: every test by name. unproven: no regression was seen, but the tests couldn't be compared one by
    one. Records from before that rule can have kept with only numbers or an exit code."""
    reason: str
    regressions: tuple[str, ...] = ()
    """Tests that passed before and don't now, or that fail and are new."""
    now_passing: tuple[str, ...] = ()
    still_failing: tuple[str, ...] = ()
    limits: tuple[str, ...] = ()


class RegressionBaseline(Record):
    """The contract's commands on the unpatched repo, in a new container from the base image."""

    target: SuiteRun
    regression: tuple[SuiteRun, ...] = ()
    acceptance: tuple[SuiteRun, ...] = ()
    fingerprint: Fingerprint
    environment: Environment
    limits: tuple[str, ...] = ()


class Check(Record):
    """One condition of a verification."""

    name: Literal["policy", "patch", "setup", "environment", "target", "regression", "acceptance"]
    result: Literal["passed", "failed", "unclear", "unavailable"]
    """unavailable: there is nothing to check it against."""
    detail: str
    execution_id: str = ""


Verdict = Literal["verified", "target_resolved", "rejected", "inconclusive", "error"]


class VerificationResult(Record):
    candidate_id: Identifier
    verdict: Verdict
    reason: str
    checks: tuple[Check, ...] = ()
    base_image_id: str
    snapshot_sha256: str
    contract_sha256: str
    patch_sha256: str = ""
    """Of the patch that was applied. Empty if none was."""
    violations: tuple[Violation, ...] = ()
    suites: tuple[SuiteComparison, ...] = ()
    """The failing command first, if it runs tests, then the regression commands."""
    environment_differences: tuple[str, ...] = ()
    limits: tuple[str, ...] = ()
    seconds: float


class RepairState(Record):
    """What is known about one candidate. Without a result, its verification never finished."""

    candidate: RepairCandidate
    patch: Patch | None = None
    container: str = ""
    executions: tuple[Execution, ...] = ()
    environment: Environment | None = None
    result: VerificationResult | None = None


class Event(Record):
    investigation_id: str
    seq: int
    at: datetime
    type: str
    data: dict[str, JsonValue]


class FinalOutcome(Record):
    """The end of an investigation in one record, for programs that show it."""

    result: str
    """The outcome that decides: of the repair, or else of the diagnosis, or else of the reproduction.
    "unfinished" if it still runs or was killed."""
    verified: bool
    """Only true if a repair is verified. target_resolved is not."""
    needs_review: bool
    """A patch was accepted that nothing showed to be free of side effects."""
    headline: str
    reason: str
    exit_code: int | None
    candidate_id: str = ""
    """The accepted repair, if there is one."""
    note: str = ""
    """What to know about an older record: it was judged by the rules of its time, and isn't judged again."""


class Listed(Record):
    """One line of the history."""

    id: str
    created_at: datetime
    repo: str
    command: str = ""
    result: str
    """As in FinalOutcome."""
    verified: bool = False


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
    diagnosis: Diagnosis | None = None
    agent: AgentUsage | None = None
    """Both only if a model investigated."""
    baseline: RegressionBaseline | None = None
    repairs: tuple[RepairState, ...] = ()
    repair_outcome: RepairOutcome | None = None
    repairer: AgentUsage | None = None
    """Both only if a repair was looked for autonomously. No tokens: no model was needed."""
    repairs_note: str = ""
    """Why no repair was verified, if there were some."""
    conclusion: Conclusion | None = None
    """None if it is still running, or was killed."""


def reasons(error: ValueError) -> str:
    """What is wrong with some input, for whoever wrote it."""
    if not hasattr(error, "errors"):
        return str(error)
    found = []
    for part in error.errors():
        place = ".".join(str(step) for step in part["loc"])
        found.append(f"{place}: {part['msg']}" if place else str(part["msg"]))
    return "; ".join(found[:5]).replace("Value error, ", "")
