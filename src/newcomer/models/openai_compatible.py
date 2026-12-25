import json
from collections.abc import Sequence
from typing import Any
from urllib.parse import urlsplit

import httpx2

from newcomer.models.types import ContextFullError, ModelError, ToolCall, ToolReply, ToolSpec, Turn

MAX_REPLY_TOKENS = 6000
SHORTEN_ABOVE = 0.75
SHORTEN_TO = 0.5
SHORTEN_HISTORY_TO = 0.65
"""Well below the limit, because each shortening makes the server read the conversation again."""
KEEP_RECENT_REPLIES = 3


class OpenAICompatibleProvider:
    """Any server with an OpenAI-style /chat/completions endpoint, such as Ollama."""

    def __init__(
        self,
        base_url: str,
        model: str,
        *,
        context_tokens: int,
        reply_timeout_seconds: float,
        seed: int = 1,
        name: str = "",
        api_key: str | None = None,
        transport: httpx2.AsyncBaseTransport | None = None,
    ) -> None:
        self.model = model
        self.context_tokens = context_tokens
        self._seed = seed
        self.settings = {
            "model": name or model,
            "context_tokens": context_tokens,
            "seed": seed,
            "local": is_on_this_computer(base_url),
        }
        self._timeout = reply_timeout_seconds
        self._client = httpx2.AsyncClient(
            base_url=base_url.rstrip("/") + "/",
            timeout=httpx2.Timeout(reply_timeout_seconds, connect=10),
            headers={"Authorization": f"Bearer {api_key}"} if api_key else {},
            transport=transport,
            trust_env=False,
        )

    def start(
        self, system: str, tools: Sequence[ToolSpec], *, history_tokens: int | None = None
    ) -> "OpenAICompatibleConversation":
        return OpenAICompatibleConversation(self, system, tools, history_tokens)

    async def close(self) -> None:
        await self._client.aclose()

    async def complete(self, body: dict[str, Any]) -> dict[str, Any]:
        try:
            response = await self._client.post(
                "chat/completions", json={"model": self.model, "seed": self._seed, **body}
            )
            response.raise_for_status()
            data: dict[str, Any] = response.json()
        except httpx2.TimeoutException:
            raise ModelError(f"The model took longer than {self._timeout:g}s to reply.") from None
        except httpx2.HTTPStatusError as error:
            raise ModelError(
                f"The model server answered {error.response.status_code}: {error.response.text[:300]}"
            ) from None
        except (httpx2.HTTPError, ValueError) as error:
            raise ModelError(f"Could not reach the model server: {error}") from None
        return data


class OpenAICompatibleConversation:
    def __init__(
        self,
        provider: OpenAICompatibleProvider,
        system: str,
        tools: Sequence[ToolSpec],
        history_tokens: int | None = None,
    ) -> None:
        self._provider = provider
        above, to = provider.context_tokens * SHORTEN_ABOVE, provider.context_tokens * SHORTEN_TO
        if history_tokens and history_tokens < above:
            above, to = history_tokens, history_tokens * SHORTEN_HISTORY_TO
        self._shorten_above, self._shorten_to = above, to
        self._messages: list[dict[str, Any]] = [{"role": "system", "content": system}]
        self._tools = [
            {
                "type": "function",
                "function": {"name": t.name, "description": t.description, "parameters": t.parameters},
            }
            for t in tools
        ]
        self._summaries: dict[int, str] = {}
        """Message index of each tool reply that is still complete, and its summary."""
        self._known_tokens = 0
        """Tokens in the first `_known_messages` messages, as counted by the server."""
        self._known_messages = 0

    async def send(self, message: str | Sequence[ToolReply]) -> Turn:
        if isinstance(message, str):
            self._messages.append({"role": "user", "content": message})
        else:
            for reply in message:
                self._summaries[len(self._messages)] = reply.summary
                self._messages.append(
                    {"role": "tool", "tool_call_id": reply.call_id, "content": reply.content}
                )
        forgotten = self._make_room()

        # Some models drop earlier reasoning when a new user message arrives, so
        # only then may the server's count go down.
        smallest_possible = max(0 if isinstance(message, str) else self._known_tokens, self._visible() // 12)
        body: dict[str, Any] = {"messages": self._messages, "max_tokens": MAX_REPLY_TOKENS}
        if self._tools:
            body["tools"] = self._tools
        data = await self._provider.complete(body)
        try:
            choice = data["choices"][0]
            reply = choice["message"]
            usage = data["usage"]
            input_tokens, output_tokens = int(usage["prompt_tokens"]), int(usage["completion_tokens"])
        except (KeyError, IndexError, TypeError, ValueError):
            raise ModelError("The model server sent a reply in an unknown format.") from None
        if input_tokens < smallest_possible * 0.9:
            raise ModelError(
                f"The model server silently cut the conversation: it read {input_tokens} tokens,"
                f" but at least {smallest_possible} were sent. Is its context window set correctly?"
            )

        # Kept exactly as received: some servers need their own fields back.
        self._messages.append(reply)
        self._known_messages, self._known_tokens = len(self._messages) - 1, input_tokens
        finish = choice.get("finish_reason")
        return Turn(
            text=reply.get("content") or "",
            tool_calls=[_tool_call(call) for call in reply.get("tool_calls") or []],
            stop="length" if finish == "length" else "refusal" if finish == "content_filter" else "done",
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            shortened=len(forgotten),
            forgotten=tuple(forgotten),
        )

    def _make_room(self) -> list[str]:
        """Replaces old tool replies with their summaries when there are too many. Returns their calls."""
        limit = self._provider.context_tokens
        if self._estimate() <= self._shorten_above:
            return []
        forgotten = []
        for index in sorted(self._summaries)[:-KEEP_RECENT_REPLIES]:
            self._messages[index] = {**self._messages[index], "content": self._summaries.pop(index)}
            forgotten.append(str(self._messages[index]["tool_call_id"]))
            # The server's count no longer describes these messages.
            self._known_messages = self._known_tokens = 0
            if self._estimate() <= self._shorten_to:
                break
        if self._estimate() > limit - MAX_REPLY_TOKENS:
            raise ContextFullError(f"The conversation no longer fits in {limit} tokens.")
        return forgotten

    def _estimate(self) -> int:
        """Tokens in the whole request, guessed on the high side where not yet counted."""
        if self._known_messages:
            return self._known_tokens + sum(map(_size, self._messages[self._known_messages :])) // 3
        return (self._characters() + len(json.dumps(self._tools))) // 3

    def _visible(self) -> int:
        return sum(len(message.get("content") or "") for message in self._messages)

    def _characters(self) -> int:
        return sum(map(_size, self._messages))


def is_on_this_computer(base_url: str) -> bool:
    return urlsplit(base_url).hostname in ("localhost", "127.0.0.1", "::1")


def _size(message: dict[str, Any]) -> int:
    return len(json.dumps(message, ensure_ascii=False))


def _tool_call(call: dict[str, Any]) -> ToolCall:
    function = call.get("function") or {}
    arguments = function.get("arguments")
    try:
        parsed = json.loads(arguments) if isinstance(arguments, str) else arguments
    except ValueError:
        parsed = None
    return ToolCall(
        str(call.get("id") or ""),
        str(function.get("name") or ""),
        parsed if isinstance(parsed, dict) else None,
    )
