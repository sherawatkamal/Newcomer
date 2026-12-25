import asyncio
import json
from collections.abc import Callable
from typing import Any

import httpx2
import pytest

from newcomer.errors import UserError
from newcomer.models.ollama import prepare_ollama
from newcomer.models.openai_compatible import OpenAICompatibleProvider
from newcomer.models.types import ContextFullError, ModelError, ToolReply, ToolSpec, Turn

TOOL = ToolSpec("look", "Looks.", {"type": "object", "properties": {}})


def provider(
    handler: Callable[[dict[str, Any]], httpx2.Response], context: int = 32768, **options: Any
) -> Any:
    return OpenAICompatibleProvider(
        "http://localhost:1/v1",
        "m",
        context_tokens=context,
        reply_timeout_seconds=5,
        transport=httpx2.MockTransport(lambda request: handler(json.loads(request.content))),
        **options,
    )


def answer(tokens: int, **message: Any) -> httpx2.Response:
    reply = {"role": "assistant", "content": "", **message}
    usage = {"prompt_tokens": tokens, "completion_tokens": 5}
    return httpx2.Response(
        200, json={"choices": [{"message": reply, "finish_reason": "stop"}], "usage": usage}
    )


def size(body: dict[str, Any]) -> int:
    return len(json.dumps(body)) // 4


def test_replies_are_sent_back_unchanged() -> None:
    bodies: list[dict[str, Any]] = []
    calls = [{"id": "c1", "type": "function", "function": {"name": "look", "arguments": '{"a": 1}'}}]

    def handle(body: dict[str, Any]) -> httpx2.Response:
        bodies.append(body)
        return answer(size(body), tool_calls=calls, reasoning="hmm", special={"x": 1})

    async def talk() -> Turn:
        conversation = provider(handle).start("system", [TOOL])
        turn: Turn = await conversation.send("hello")
        await conversation.send([ToolReply("c1", "seen", "short")])
        return turn

    turn = asyncio.run(talk())
    assert turn.tool_calls[0].arguments == {"a": 1}
    assert bodies[1]["messages"][2] == {
        "role": "assistant", "content": "", "tool_calls": calls, "reasoning": "hmm", "special": {"x": 1},
    }  # fmt: skip
    assert bodies[1]["messages"][3] == {"role": "tool", "tool_call_id": "c1", "content": "seen"}


def test_invalid_arguments_are_reported_not_raised() -> None:
    calls = [{"id": "c1", "function": {"name": "look", "arguments": "{oops"}}]
    turn = asyncio.run(
        provider(lambda body: answer(size(body), tool_calls=calls)).start("s", [TOOL]).send("hi")
    )
    assert turn.tool_calls[0].arguments is None


def test_old_output_is_shortened_before_the_context_is_full() -> None:
    bodies: list[dict[str, Any]] = []

    def handle(body: dict[str, Any]) -> httpx2.Response:
        bodies.append(body)
        return answer(size(body))

    async def talk() -> None:
        conversation = provider(handle, context=20000).start("RULES", [TOOL])
        await conversation.send("README TEXT")
        for number in range(12):
            await conversation.send([ToolReply(f"c{number}", "x" * 6000, f"summary {number}")])

    asyncio.run(talk())
    last = [message["content"] for message in bodies[-1]["messages"]]
    assert last[:2] == ["RULES", "README TEXT"]
    assert "summary 0" in last
    assert last[-1] == "x" * 6000
    assert all(size(body) < 20000 for body in bodies)


def test_a_conversation_that_can_not_fit_is_an_error() -> None:
    conversation = provider(lambda body: answer(size(body)), context=8000).start("s", [])
    with pytest.raises(ContextFullError):
        asyncio.run(conversation.send("x" * 60000))


def test_a_silently_cut_conversation_is_noticed() -> None:
    conversation = provider(lambda body: answer(2048)).start("s", [])
    with pytest.raises(ModelError, match="silently cut"):
        asyncio.run(conversation.send("word " * 12000))


@pytest.mark.parametrize(
    "response", [httpx2.Response(500, text="no memory"), httpx2.Response(200, json={}), httpx2.Response(200)]
)
def test_server_problems_are_model_errors(response: httpx2.Response) -> None:
    with pytest.raises(ModelError):
        asyncio.run(provider(lambda _: response).start("s", []).send("hi"))


def test_the_key_is_sent_but_never_shown() -> None:
    seen = []

    def handle(request: httpx2.Request) -> httpx2.Response:
        seen.append(request.headers["authorization"])
        return httpx2.Response(401, text="bad key")

    remote = OpenAICompatibleProvider(
        "http://localhost:1/v1", "m", context_tokens=9000, reply_timeout_seconds=5, api_key="k-123",
        transport=httpx2.MockTransport(handle),
    )  # fmt: skip
    with pytest.raises(ModelError) as error:
        asyncio.run(remote.start("s", []).send("hi"))
    assert seen == ["Bearer k-123"]
    assert "k-123" not in str(error.value)


def ollama(context: int, status: int = 200) -> tuple[httpx2.MockTransport, dict[str, Any]]:
    created: dict[str, Any] = {}

    def handle(request: httpx2.Request) -> httpx2.Response:
        if request.url.path == "/api/show":
            return httpx2.Response(status, json={"capabilities": ["tools"]})
        if request.url.path == "/api/create":
            created.update(json.loads(request.content))
        if request.url.path == "/api/ps":
            loaded = [{"name": f"{created['model']}:latest", "context_length": context}]
            return httpx2.Response(200, json={"models": loaded})
        return httpx2.Response(200, json={})

    return httpx2.MockTransport(handle), created


def test_ollama_context_is_set_and_checked() -> None:
    transport, created = ollama(32768)
    name = asyncio.run(prepare_ollama("http://localhost:1/v1", "q:9b", 32768, lambda _: None, transport))
    assert name == created["model"] == "newcomer-q-9b-32768"
    assert created["from"] == "q:9b"
    assert created["parameters"]["num_ctx"] == 32768

    transport, _ = ollama(4096)
    with pytest.raises(UserError, match="4096 tokens of context instead of 32768"):
        asyncio.run(prepare_ollama("http://localhost:1/v1", "q:9b", 32768, lambda _: None, transport))


def test_a_missing_ollama_model_says_how_to_get_it() -> None:
    transport, _ = ollama(1, status=404)
    with pytest.raises(UserError, match="ollama pull q:9b"):
        asyncio.run(prepare_ollama("http://localhost:1/v1", "q:9b", 32768, lambda _: None, transport))


@pytest.mark.parametrize("seed", [1, 42])
def test_the_seed_is_sent_with_every_request_and_recorded(seed: int) -> None:
    bodies: list[dict[str, Any]] = []

    def handle(body: dict[str, Any]) -> httpx2.Response:
        bodies.append(body)
        return answer(size(body))

    async def talk() -> Any:
        model = provider(handle, seed=seed)
        conversation = model.start("s", [])
        await conversation.send("one")
        await conversation.send("two")
        return model.settings

    assert asyncio.run(talk()) == {"model": "m", "context_tokens": 32768, "seed": seed, "local": True}
    assert [body["seed"] for body in bodies] == [seed, seed]


def test_a_limit_for_the_history_shortens_earlier() -> None:
    sent = []

    def handle(body: dict[str, Any]) -> httpx2.Response:
        sent.append(body)
        calls = [{"id": f"call{len(sent)}", "function": {"name": "tool", "arguments": "{}"}}]
        return answer(size(body), tool_calls=calls)

    async def talk() -> list[Turn]:
        conversation = provider(handle, context=32768).start("RULES", [TOOL], history_tokens=3000)
        turns = [await conversation.send("hi")]
        for number in range(1, 9):
            turns.append(
                await conversation.send([ToolReply(f"call{number}", "x" * 1500, f"SUMMARY{number}")])
            )
        return turns

    turns = asyncio.run(talk())
    forgotten = [name for turn in turns for name in turn.forgotten]
    assert forgotten[:2] == ["call1", "call2"], "the oldest first"
    assert not {"call6", "call7", "call8"} & set(forgotten), "the latest stay"
    assert "SUMMARY1" in json.dumps(sent[-1]) and max(turn.input_tokens for turn in turns) < 4000
