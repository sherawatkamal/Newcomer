"""Sets Ollama's context window, which its OpenAI-compatible API can't do."""

import re
from collections.abc import Callable
from typing import Any

import httpx2

from newcomer.errors import UserError

# Many models come with settings meant for chatting. A repetition penalty works
# against quoting a README word for word.
_SETTINGS = {"temperature": 0.2, "presence_penalty": 0}

_CLOUD_NAME = re.compile(r":(?:[^/:]*-)?cloud\s*$", re.IGNORECASE)
"""How Ollama names them: gemma4:cloud, or gemma4:31b-cloud."""
_REFUSED = (
    "{model} runs in Ollama's cloud, so the project's code would leave this computer. Newcomer only uses "
    "models that run here."
)


def runs_in_cloud(model: str, shown: dict[str, Any]) -> bool:
    """By its name, or by what Ollama says about it."""
    return bool(_CLOUD_NAME.search(model) or shown.get("remote_host") or shown.get("remote_model"))


async def prepare_ollama(
    base_url: str,
    model: str,
    context_tokens: int,
    log: Callable[[str], None],
    transport: httpx2.AsyncBaseTransport | None = None,
) -> str:
    """Loads a copy of the model's settings with the right context window, and checks it.

    Returns the name to use. The copy shares the model's files, so it takes no space.
    """
    root = re.sub(r"/v1/?$", "", base_url)
    if runs_in_cloud(model, {}):
        raise UserError(_REFUSED.format(model=model))
    async with httpx2.AsyncClient(base_url=root, timeout=300, trust_env=False, transport=transport) as client:
        try:
            version = await client.get("/api/version")
        except httpx2.HTTPError:
            raise UserError(f"Ollama isn't running at {root}. Start it with: ollama serve") from None
        if version.is_error:
            log(
                f"{root} is not Ollama, so its context window can't be checked, and neither can whether it "
                "passes requests on to another computer"
            )
            return model
        if await cloud_is_on(client):
            log(
                "Ollama's cloud features are on. Newcomer refuses cloud models. To turn them off in Ollama "
                "itself, start it with OLLAMA_NO_CLOUD=1"
            )
        shown = await client.post("/api/show", json={"model": model})
        if shown.status_code == 404:
            raise UserError(f"Ollama doesn't have the model {model}. Download it with: ollama pull {model}")
        if shown.is_success and runs_in_cloud(model, shown.json()):
            raise UserError(_REFUSED.format(model=model))
        if "tools" not in shown.json().get("capabilities", ["tools"]):
            raise UserError(f"{model} can't use tools, which Newcomer needs.")

        name = f"newcomer-{re.sub(r'[^a-zA-Z0-9.]+', '-', model)}-{context_tokens}"
        parameters = {**_SETTINGS, "num_ctx": context_tokens}
        await _ok(
            client, "/api/create", {"model": name, "from": model, "parameters": parameters, "stream": False}
        )
        log(f"Loading {model} with a context window of {context_tokens} tokens")
        await _ok(client, "/api/generate", {"model": name, "keep_alive": "15m"})

        loaded = (await client.get("/api/ps")).json().get("models", [])
        actual = next((m.get("context_length", 0) for m in loaded if m["name"].split(":")[0] == name), 0)
        if actual < context_tokens:
            raise UserError(
                f"Ollama loaded {model} with {actual} tokens of context instead of {context_tokens}."
            )
    return name


async def cloud_is_on(client: httpx2.AsyncClient) -> bool | None:
    """None if Ollama doesn't say. The address isn't documented, and older versions don't have it."""
    try:
        answer = await client.get("/api/status")
        disabled = answer.json()["cloud"]["disabled"] if answer.is_success else None
        return not disabled if isinstance(disabled, bool) else None
    except (httpx2.HTTPError, ValueError, KeyError, TypeError):
        return None


async def _ok(client: httpx2.AsyncClient, path: str, body: dict[str, Any]) -> None:
    response = await client.post(path, json=body)
    if response.is_error:
        raise UserError(f"Ollama refused {path}: {response.text[:300]}")
