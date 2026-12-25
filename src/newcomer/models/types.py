from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, Any]
    """A JSON Schema object."""


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any] | None
    """None if the model didn't write valid JSON."""


@dataclass(frozen=True)
class ToolReply:
    call_id: str
    content: str
    summary: str
    """One line that replaces the content if the conversation gets too long."""


@dataclass(frozen=True)
class Turn:
    text: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    stop: Literal["done", "length", "refusal"] = "done"
    input_tokens: int = 0
    output_tokens: int = 0
    shortened: int = 0
    """How many earlier tool replies were replaced by their summary before this request."""
    forgotten: tuple[str, ...] = ()
    """The ids of the calls that those replies answered. The model can no longer see them."""


class ModelError(Exception):
    """The model couldn't answer. Never the README's fault."""


class ContextFullError(ModelError):
    """The conversation no longer fits, even after shortening old outputs."""


class Conversation(Protocol):
    """One conversation. The provider keeps the history in its own format."""

    async def send(self, message: str | Sequence[ToolReply]) -> Turn: ...


class Provider(Protocol):
    @property
    def context_tokens(self) -> int: ...

    @property
    def settings(self) -> dict[str, Any]:
        """What to record about the model in the run's log. Never a key."""

    def start(
        self, system: str, tools: Sequence[ToolSpec], *, history_tokens: int | None = None
    ) -> Conversation:
        """`history_tokens`: from this size on, old tool replies are replaced by their summaries.
        Without it, only when the context fills up."""
