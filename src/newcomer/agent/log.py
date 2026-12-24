from dataclasses import dataclass, field
from typing import Any, Literal

from newcomer.agent.basis import Decision, Purpose

SHOWN_START = 2000
SHOWN_END = 4000


@dataclass
class Step:
    """One thing the agent did, or tried to do."""

    number: int
    tool: Literal["run_command", "start_background_process", "check_url"]
    input: str
    purpose: Purpose = "look"
    quote: str = ""
    decision: Decision = field(default_factory=lambda: Decision("look"))
    exit_code: int | None = None
    timed_out: bool = False
    is_server: bool = False
    """It was stopped early, because it kept listening on a port."""
    running: bool = False
    """For a background process: it was still running when we last looked."""
    status: int | None = None
    """For check_url: the HTTP status."""
    output: str = ""
    seconds: float = 0

    @property
    def refused(self) -> bool:
        return not self.decision.allowed

    @property
    def from_readme(self) -> bool:
        return self.decision.kind in ("exact", "interpreted")

    @property
    def outcome(self) -> str:
        if self.refused:
            return "not run"
        if self.tool == "check_url":
            return f"status {self.status}" if self.status else "no answer"
        if self.running:
            return "running"
        if self.is_server:
            return "stopped: it is a server"
        return "timed out" if self.timed_out else f"exit {self.exit_code}"

    @property
    def failed(self) -> bool:
        """Something the README asked for did not work. A timeout proves nothing."""
        if self.refused or self.timed_out:
            return False
        if self.tool == "check_url":
            return self.status is None or self.status >= 400
        if self.tool == "start_background_process":
            return not self.running
        return self.exit_code != 0 and self.decision.kind not in ("look",)


def readme_step_failed(steps: list[Step]) -> bool:
    """A page that doesn't answer counts only once the README's server was started."""
    for number, step in enumerate(steps):
        started = any(s.tool == "start_background_process" and s.from_readme for s in steps[:number])
        if step.failed and (step.from_readme or (step.tool == "check_url" and started)):
            return True
    return False


@dataclass(frozen=True)
class Claim:
    """What the agent said when it finished. Not trusted without proof."""

    result: Literal["passed", "stuck", "blocked"]
    proof_steps: list[int]
    readme_step: str
    likely_cause: str


@dataclass(frozen=True)
class ReviewerAnswer:
    """One try of the Reviewer, kept whether or not it was accepted."""

    answer: dict[str, Any] | None
    text: str
    rejected_because: str
    """Empty if it was accepted."""


def shorten(text: str, saved_at: str | None = None) -> str:
    if len(text) <= SHOWN_START + SHOWN_END:
        return text
    removed = len(text) - SHOWN_START - SHOWN_END
    where = f" The full output is in {saved_at}." if saved_at else ""
    return f"{text[:SHOWN_START]}\n[... {removed} characters removed.{where} ...]\n{text[-SHOWN_END:]}"
