import asyncio
import json
from collections.abc import Callable, Sequence
from typing import Any
from urllib.parse import urlsplit

import httpx2

from newcomer.models.types import (
    ContextFullError,
    ModelError,
    Retry,
    ToolCall,
    ToolReply,
    ToolSpec,
    TransientModelError,
    Turn,
)

MAX_REPLY_TOKENS = 6000
SHORTEN_ABOVE = 0.75
SHORTEN_TO = 0.5
SHORTEN_HISTORY_TO = 0.65
"""Well below the limit, because each shortening makes the server read the conversation again."""
KEEP_RECENT_REPLIES = 3
NEW_CHARACTERS_PER_TOKEN = 3
"""For text that no server has counted yet. Real text has more, so this guesses on the high side."""
REMOVED_CHARACTERS_PER_TOKEN = 4
"""For text that is taken away. Guesses that less room was won, so again on the high side."""

RETRY_WAITS = (2.0, 8.0)
"""Seconds before each retry, so there are never more than two."""
TRANSIENT_STATUS = frozenset({408, 429, 500, 502, 503, 504})
"""Ollama also answers 500 when it can't read a tool call that the model wrote. The next one may be fine."""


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
        self,
        system: str,
        tools: Sequence[ToolSpec],
        *,
        history_tokens: int | None = None,
        on_retry: Callable[[Retry], None] | None = None,
    ) -> "OpenAICompatibleConversation":
        return OpenAICompatibleConversation(self, system, tools, history_tokens, on_retry)

    async def close(self) -> None:
        await self._client.aclose()

    async def complete(
        self, body: dict[str, Any], on_retry: Callable[[Retry], None] | None = None
    ) -> dict[str, Any]:
        """Sends the same request again after a failure that may pass, if `on_retry` allows it."""
        waits = RETRY_WAITS if on_retry else ()
        for number, wait in enumerate(waits, 1):
            try:
                return await self._request(body)
            except TransientModelError as error:
                assert on_retry
                on_retry(Retry(number, len(waits), str(error), error.status, wait))
            await asyncio.sleep(wait)
        return await self._request(body)

    async def _request(self, body: dict[str, Any]) -> dict[str, Any]:
        try:
            response = await self._client.post(
                "chat/completions", json={"model": self.model, "seed": self._seed, **body}
            )
            response.raise_for_status()
            data: dict[str, Any] = response.json()
        except httpx2.ConnectTimeout:
            raise TransientModelError("The model server did not accept the connection in time.") from None
        except httpx2.TimeoutException:
            # Not sent again: the time for one reply is the user's limit, and it was used up.
            raise ModelError(f"The model took longer than {self._timeout:g}s to reply.") from None
        except httpx2.HTTPStatusError as error:
            status = error.response.status_code
            reason = f"The model server answered {status}: {error.response.text[:300]}"
            if status in TRANSIENT_STATUS:
                raise TransientModelError(reason, status) from None
            raise ModelError(reason) from None
        except (httpx2.NetworkError, httpx2.RemoteProtocolError) as error:
            raise TransientModelError(f"Could not reach the model server: {error}") from None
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
        on_retry: Callable[[Retry], None] | None = None,
    ) -> None:
        self._provider = provider
        self._on_retry = on_retry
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
        self._counted_tokens = 0
        """Tokens in the first `_counted_messages` messages: what the server counted for the last request
        and its reply. Only text removed since then is estimated."""
        self._counted_messages = 0
        self._last_input = 0
        """What the server counted for the last request."""
        self._shortened = False
        """Whether something was removed since then, so that the next count may be smaller."""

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
        may_shrink = isinstance(message, str) or self._shortened
        smallest_possible = max(0 if may_shrink else self._last_input, self._visible() // 12)
        estimated = self._estimate()
        body: dict[str, Any] = {"messages": self._messages, "max_tokens": MAX_REPLY_TOKENS}
        if self._tools:
            body["tools"] = self._tools
        data = await self._provider.complete(body, self._on_retry)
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
        # The reply counts with its reasoning, although a server may leave that out later.
        self._counted_messages, self._counted_tokens = len(self._messages), input_tokens + output_tokens
        self._last_input, self._shortened = input_tokens, False
        finish = choice.get("finish_reason")
        return Turn(
            text=reply.get("content") or "",
            tool_calls=[_tool_call(call) for call in reply.get("tool_calls") or []],
            stop="length" if finish == "length" else "refusal" if finish == "content_filter" else "done",
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            estimated_tokens=estimated,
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
            old = self._messages[index]
            self._messages[index] = {**old, "content": self._summaries.pop(index)}
            forgotten.append(str(old["tool_call_id"]))
            if index < self._counted_messages:
                removed = _size(old) - _size(self._messages[index])
                self._counted_tokens -= max(0, removed) // REMOVED_CHARACTERS_PER_TOKEN
            self._shortened = True
            if self._estimate() <= self._shorten_to:
                break
        if (needed := self._estimate()) > limit - MAX_REPLY_TOKENS:
            counted = f"The server counted {self._last_input} in the last one. " if self._last_input else ""
            raise ContextFullError(
                f"The conversation no longer fits in {limit} tokens: the next request is estimated at "
                f"{needed}, and {MAX_REPLY_TOKENS} are kept free for the reply. {counted}".rstrip()
            )
        return forgotten

    def _estimate(self) -> int:
        """Tokens in the whole request: counted by the server as far as possible, and the rest guessed on
        the high side. The size of a counted message says little: it can hold reasoning that the server
        leaves out."""
        new = sum(map(_size, self._messages[self._counted_messages :]))
        if not self._counted_messages:
            new += len(json.dumps(self._tools))
        return self._counted_tokens + new // NEW_CHARACTERS_PER_TOKEN

    def _visible(self) -> int:
        return sum(len(message.get("content") or "") for message in self._messages)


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
