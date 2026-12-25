import asyncio
import json
from collections.abc import Callable
from typing import Any

import httpx2
import pytest

from newcomer.errors import UserError
from newcomer.models import openai_compatible
from newcomer.models.ollama import prepare_ollama
from newcomer.models.openai_compatible import OpenAICompatibleProvider
from newcomer.models.types import (
    ContextFullError,
    ModelError,
    Retry,
    ToolReply,
    ToolSpec,
    TransientModelError,
    Turn,
)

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


# --- How full the conversation is ---


class Reasoning:
    """A server like Ollama: it counts the reasoning of a reply when it writes it, and leaves it out of the
    next requests."""

    def __init__(self, reasoning: int, *, keeps: bool = False) -> None:
        self.reasoning, self.keeps = reasoning, keeps
        self.sizes: list[int] = []

    def __call__(self, body: dict[str, Any]) -> httpx2.Response:
        sent = [{k: v for k, v in m.items() if self.keeps or k != "reasoning"} for m in body["messages"]]
        self.sizes.append(len(json.dumps([sent, body.get("tools")])) // 4)
        reply = {"role": "assistant", "content": "", "reasoning": "hm, " * self.reasoning}
        reply["tool_calls"] = [  # type: ignore[assignment]
            {"id": f"c{len(self.sizes)}", "function": {"name": "look", "arguments": "{}"}}
        ]
        usage = {"prompt_tokens": self.sizes[-1], "completion_tokens": self.reasoning + 20}
        return httpx2.Response(
            200, json={"choices": [{"message": reply, "finish_reason": "stop"}], "usage": usage}
        )


def talk(server: Reasoning, replies: int, size: int, **options: Any) -> list[Turn]:
    async def go() -> list[Turn]:
        conversation = provider(server).start("RULES", [TOOL], **options)
        turns = [await conversation.send("hi")]
        for number in range(1, replies):
            turns.append(await conversation.send([ToolReply(f"c{number}", "x" * size, "short")]))
        return turns

    return asyncio.run(go())


def test_reasoning_that_the_server_leaves_out_does_not_fill_the_conversation() -> None:
    """A public project's run: 40,000 tokens of reasoning in all, but never 12,000 in one request."""
    server = Reasoning(2000)
    turns = talk(server, 20, 1500, history_tokens=6000)
    assert sum(turn.output_tokens for turn in turns) > 32768 > 3 * max(server.sizes)
    assert any(turn.shortened for turn in turns), "the estimate was wrong after shortening"


def test_the_estimate_is_never_too_low() -> None:
    """Whether or not the server sends the reasoning to the model again."""
    for keeps in (False, True):
        for turn in talk(Reasoning(300, keeps=keeps), 12, 3000, history_tokens=6000):
            assert turn.input_tokens <= turn.estimated_tokens


def test_a_conversation_that_is_really_full_still_ends() -> None:
    server = Reasoning(4000, keeps=True)
    with pytest.raises(ContextFullError, match=r"estimated at \d+, and 6000 are kept free .* counted \d+"):
        talk(server, 20, 1500, history_tokens=6000)
    assert max(server.sizes) + openai_compatible.MAX_REPLY_TOKENS <= 32768


# --- Trying again ---

BUSY = httpx2.Response(503, text="busy")


def ask(
    monkeypatch: pytest.MonkeyPatch, *answers: httpx2.Response | Exception, retry: bool = True
) -> tuple[Any, list[Retry], list[dict[str, Any]]]:
    monkeypatch.setattr(openai_compatible, "RETRY_WAITS", (0.01, 0.02))
    left, retries, bodies = list(answers), list[Retry](), list[dict[str, Any]]()

    def handle(body: dict[str, Any]) -> httpx2.Response:
        bodies.append(body)
        one = left.pop(0)
        if isinstance(one, Exception):
            raise one
        return one

    async def go() -> Any:
        conversation = provider(handle).start("s", [], on_retry=retries.append if retry else None)
        try:
            return await conversation.send("hi")
        except ModelError as error:
            return error

    result = asyncio.run(go())
    assert len(bodies) == len(answers), "no more and no fewer requests than expected"
    return result, retries, bodies


@pytest.mark.parametrize(
    "failure",
    [
        httpx2.Response(500, text="XML syntax error"), BUSY, httpx2.Response(429),
        httpx2.ConnectError("refused"), httpx2.ReadError("reset"), httpx2.ConnectTimeout("slow"),
        httpx2.RemoteProtocolError("closed"),
    ],
)  # fmt: skip
def test_a_failure_that_passes_is_tried_again(
    monkeypatch: pytest.MonkeyPatch, failure: httpx2.Response | Exception
) -> None:
    turn, retries, bodies = ask(monkeypatch, failure, answer(100))
    assert isinstance(turn, Turn) and turn.input_tokens == 100
    assert [(r.number, r.most, r.wait_seconds) for r in retries] == [(1, 2, 0.01)]
    assert retries[0].status == (failure.status_code if isinstance(failure, httpx2.Response) else None)
    assert bodies[0] == bodies[1], "exactly the same request, so nothing is in the conversation twice"


def test_there_are_at_most_two_retries(monkeypatch: pytest.MonkeyPatch) -> None:
    assert openai_compatible.RETRY_WAITS == (2.0, 8.0)
    error, retries, _ = ask(monkeypatch, BUSY, BUSY, BUSY)
    assert isinstance(error, TransientModelError) and "503" in str(error)
    assert [retry.number for retry in retries] == [1, 2]


@pytest.mark.parametrize(
    "failure",
    [
        httpx2.Response(400), httpx2.Response(401), httpx2.Response(404), httpx2.Response(501),
        httpx2.Response(200, text="not JSON"), httpx2.Response(200, json={}), httpx2.ReadTimeout("slow"),
    ],
)  # fmt: skip
def test_a_permanent_failure_is_not_tried_again(
    monkeypatch: pytest.MonkeyPatch, failure: httpx2.Response | Exception
) -> None:
    error, retries, _ = ask(monkeypatch, failure)
    assert isinstance(error, ModelError) and not isinstance(error, TransientModelError)
    assert retries == []


def test_a_permanent_failure_after_a_transient_one_ends_it(monkeypatch: pytest.MonkeyPatch) -> None:
    error, retries, _ = ask(monkeypatch, BUSY, httpx2.Response(400, text="too long"))
    assert "400" in str(error) and len(retries) == 1


def test_nothing_is_tried_again_unless_someone_records_it(monkeypatch: pytest.MonkeyPatch) -> None:
    """README mode has no events for it, so it works as before."""
    error, _, _ = ask(monkeypatch, BUSY, retry=False)
    assert isinstance(error, TransientModelError)


# --- Models that don't run here ---


def test_cloud_models_are_refused_by_name_before_any_request() -> None:
    def handle(request: httpx2.Request) -> httpx2.Response:
        raise AssertionError("nothing may be sent")

    for name in ("gemma4:cloud", "gemma4:31b-cloud", "Gemma4:CLOUD "):
        with pytest.raises(UserError, match="runs in Ollama's cloud"):
            asyncio.run(
                prepare_ollama("http://localhost:1/v1", name, 9, lambda _: None, httpx2.MockTransport(handle))
            )


def test_a_model_that_stands_for_a_remote_one_is_refused() -> None:
    asked = []

    def handle(request: httpx2.Request) -> httpx2.Response:
        asked.append(request.url.path)
        remote = {"remote_host": "https://ollama.com:443", "remote_model": "big", "capabilities": ["tools"]}
        return httpx2.Response(200, json=remote if request.url.path == "/api/show" else {})

    with pytest.raises(UserError, match="runs in Ollama's cloud"):
        asyncio.run(
            prepare_ollama("http://localhost:1/v1", "mine", 9, lambda _: None, httpx2.MockTransport(handle))
        )
    assert "/api/create" not in asked and "/api/generate" not in asked


@pytest.mark.parametrize(("disabled", "told"), [(True, False), (False, True), (None, False)])
def test_it_says_if_the_cloud_features_are_on(disabled: bool | None, told: bool) -> None:
    transport, _ = ollama(32768)

    def handle(request: httpx2.Request) -> httpx2.Response:
        if request.url.path == "/api/status":
            state = {"cloud": {"disabled": disabled, "source": "env"}}
            return httpx2.Response(404) if disabled is None else httpx2.Response(200, json=state)
        return transport.handler(request)  # type: ignore[return-value]

    log: list[str] = []
    asyncio.run(
        prepare_ollama("http://localhost:1/v1", "my-cloud", 32768, log.append, httpx2.MockTransport(handle))
    )
    assert any("OLLAMA_NO_CLOUD=1" in line for line in log) is told
