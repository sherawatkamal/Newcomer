"""Says whether what Newcomer needs is there. Only fixed commands and the configured model server."""

import asyncio
import platform
import re
from importlib.metadata import version
from pathlib import Path
from typing import Any

import httpx2
from pydantic import BaseModel

from newcomer.errors import UserError
from newcomer.models.ollama import _CLOUD_NAME as CLOUD_NAME
from newcomer.sandbox.docker_cli import docker, docker_ok
from newcomer.sandbox.image import firewall_tag, sandbox_tag

SECONDS = 8


class Tool(BaseModel):
    available: bool
    version: str = ""
    problem: str = ""
    """What is wrong, and what to do about it."""


class DockerTool(Tool):
    memory_mb: int | None = None
    image_ready: bool = False
    """False: the first investigation builds the image, which takes a few minutes."""


class Model(BaseModel):
    name: str
    size_bytes: int
    parameters: str
    quantization: str
    tools: bool | None
    """Newcomer needs a model that can use tools. None if Ollama doesn't say."""


class ModelServer(Tool):
    url: str
    models: tuple[Model, ...] = ()
    """Only those that Ollama says run on this computer. The engine refuses the others too."""
    cloud_models: int = 0
    """How many were left out."""


class Diagnostics(BaseModel):
    newcomer: str
    python: str
    system: str
    database: str
    docker: DockerTool
    git: Tool
    ollama: ModelServer


async def check_docker() -> DockerTool:
    try:
        async with asyncio.timeout(SECONDS):
            found = await docker_ok("version", "--format", "{{.Server.Version}}")
            memory = await docker_ok("info", "--format", "{{.MemTotal}}")
            images = [
                (await docker("image", "inspect", tag)).exit_code == 0
                for tag in (firewall_tag(), sandbox_tag())
            ]
    except TimeoutError:
        return DockerTool(available=False, problem="Docker doesn't answer. Restart it and try again.")
    except (UserError, RuntimeError, OSError) as error:
        return DockerTool(available=False, problem=str(error))
    return DockerTool(
        available=True,
        version=found,
        memory_mb=int(memory) // (1024 * 1024) if memory.isdecimal() else None,
        image_ready=all(images),
    )


async def check_git() -> Tool:
    try:
        process = await asyncio.create_subprocess_exec(
            "git", "--version", stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
        )  # fmt: skip
        output, _ = await process.communicate()
    except OSError:
        return Tool(available=False, problem="Git is not installed, or not on your PATH.")
    if process.returncode != 0:
        return Tool(available=False, problem="Git is installed but doesn't work.")
    return Tool(
        available=True, version=output.decode("utf-8", "replace").strip().removeprefix("git version ")
    )


async def check_ollama(base_url: str, transport: httpx2.AsyncBaseTransport | None = None) -> ModelServer:
    root = re.sub(r"/v1/?$", "", base_url)
    try:
        async with httpx2.AsyncClient(
            base_url=root, timeout=SECONDS, trust_env=False, transport=transport
        ) as client:
            answer = await client.get("/api/version")
            answer.raise_for_status()
            listed: list[dict[str, Any]] = (await client.get("/api/tags")).json().get("models", [])
            # Copies that prepare_ollama() made of another model's settings.
            own = [model for model in listed if not str(model["name"]).startswith("newcomer-")]
            asked = await asyncio.gather(*(_model(client, model) for model in own[:50]))
            models = [model for model in asked if model]
            return ModelServer(
                url=root,
                available=True,
                version=str(answer.json()["version"]),
                models=tuple(models),
                cloud_models=len(asked) - len(models),
            )
    except httpx2.HTTPError:
        return ModelServer(
            url=root, available=False, problem="Ollama isn't running. Start it with: ollama serve"
        )
    except (ValueError, KeyError, TypeError, AttributeError):
        return ModelServer(url=root, available=False, problem="The server there doesn't answer like Ollama.")


async def _model(client: httpx2.AsyncClient, listed: dict[str, Any]) -> Model | None:
    """None if it runs in Ollama's cloud, by the same signs as in prepare_ollama()."""
    name = str(listed["name"])
    shown = await client.post("/api/show", json={"model": name})
    known: dict[str, Any] = shown.json() if shown.is_success else {}
    if CLOUD_NAME.search(name) or any(
        m.get(k) for m in (listed, known) for k in ("remote_host", "remote_model")
    ):
        return None
    abilities = known.get("capabilities")
    details = listed.get("details") or known.get("details") or {}
    return Model(
        name=name,
        size_bytes=int(listed.get("size", 0)),
        parameters=str(details.get("parameter_size", "")),
        quantization=str(details.get("quantization_level", "")),
        tools="tools" in abilities if isinstance(abilities, list) else None,
    )


async def diagnose_computer(base_url: str, database: Path) -> Diagnostics:
    docker_tool, git, ollama = await asyncio.gather(check_docker(), check_git(), check_ollama(base_url))
    return Diagnostics(
        newcomer=version("newcomer"),
        python=platform.python_version(),
        system=f"{platform.system()} {platform.release()}, {platform.machine()}",
        database=str(database),
        docker=docker_tool,
        git=git,
        ollama=ollama,
    )
