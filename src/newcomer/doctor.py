"""Says whether this computer has what Newcomer needs, and what to do if not. It only looks: it never
installs, starts, builds or changes anything, and asks nobody but Docker and the model server here."""

import argparse
import asyncio
import os
import platform
import re
import shutil
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from importlib.metadata import version
from pathlib import Path
from typing import Any, Literal

import httpx2

from newcomer.errors import UserError
from newcomer.models.ollama import cloud_is_on, runs_in_cloud
from newcomer.models.openai_compatible import is_on_this_computer
from newcomer.sandbox.docker_cli import docker, docker_ok
from newcomer.sandbox.image import firewall_tag, sandbox_tag
from newcomer.terminal import OutputClosedError, clean, write_output

Status = Literal["ok", "note", "problem"]

EXIT_PROBLEM = 1
SECONDS = 10.0
OLDEST_PYTHON = (3, 11)
GB = 1000**3
GIB = 1024**3

IMAGE_GB = 2
SPARE_GB = 5
"""Room for the containers and what is installed in them."""
DOCKER_GIB = 3.5
"""With less, two containers of a useful size don't fit. A Docker set to 4 GB reports a little less."""
COMPUTER_GIB = 16
"""For the default model and Docker at the same time."""
MODEL_GB = 8
"""The default model's download."""


@dataclass(frozen=True)
class Check:
    name: str
    status: Status
    found: str
    advice: str = ""


def doctor(argv: Sequence[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="newcomer doctor",
        description="Checks that this computer has what Newcomer needs. It installs and changes nothing.",
        epilog="Exit codes: 0 ready (notes may remain), 1 something is missing, 2 error.",
        allow_abbrev=False,
    )
    parser.add_argument("--model", default="qwen3.5:9b", help="the model to look for (default %(default)s)")
    parser.add_argument(
        "--base-url",
        metavar="URL",
        default="http://127.0.0.1:11434/v1",
        help="model server (default: Ollama)",
    )
    args = parser.parse_args(argv)
    if not is_on_this_computer(args.base_url):
        raise UserError("Only models on this computer are supported so far.")
    try:
        return asyncio.run(_doctor(args.base_url, args.model))
    except KeyboardInterrupt:
        return 130
    except OutputClosedError:
        return 141


async def _doctor(base_url: str, model: str) -> int:
    groups = await asyncio.gather(check_git(), check_docker(), check_ollama(base_url, model))
    checks = [check_python(), check_system(), *(check for group in groups for check in group)]
    checks += [check_memory(), check_disk(Path.home())]
    await write_output(render(checks), "stdout")
    return EXIT_PROBLEM if any(check.status == "problem" for check in checks) else 0


def render(checks: Sequence[Check]) -> str:
    marks = {"ok": "ok", "note": "note", "problem": "PROBLEM"}
    lines = [f"Newcomer {version('newcomer')}", ""]
    for check in checks:
        lines.append(f"  {marks[check.status]:<9}{check.name:<15}{clean(check.found)}")
        lines += [f"  {'':<24}{line}" for line in clean(check.advice).splitlines()]
    problems = [check.name for check in checks if check.status == "problem"]
    lines += ["", f"Not ready: {', '.join(problems)}." if problems else "Ready."]
    if problems and set(problems) <= {"Ollama", "Model"}:
        lines.append("Without a model you can still use --run, and investigate without --diagnose or --fix.")
    return "\n".join(lines) + "\n"


def check_python(running: tuple[int, int] | None = None) -> Check:
    running = running or sys.version_info[:2]
    if running < OLDEST_PYTHON:
        return Check("Python", "problem", platform.python_version(), "Newcomer needs Python 3.11 or newer.")
    return Check("Python", "ok", platform.python_version())


def check_system(name: str | None = None) -> Check:
    name = name or platform.system()
    if name not in ("Darwin", "Linux"):
        return Check("System", "problem", name, "Newcomer runs on macOS and Linux only.")
    return Check("System", "ok", f"{'macOS' if name == 'Darwin' else name}, {platform.machine()}")


async def check_git() -> list[Check]:
    advice = "Install it from https://git-scm.com/downloads"
    try:
        async with asyncio.timeout(SECONDS):
            process = await asyncio.create_subprocess_exec(
                "git", "--version", stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
            )  # fmt: skip
            output, _ = await process.communicate()
    except OSError:
        return [Check("Git", "problem", "not installed, or not on your PATH", advice)]
    except TimeoutError:
        return [Check("Git", "problem", "it doesn't answer", "Run this yourself to see why: git --version")]
    if process.returncode != 0:
        # On a Mac without the command line tools, `git` exists but only asks to install them.
        return [
            Check("Git", "problem", "it is there, but doesn't work", "Run this to see why: git --version")
        ]
    return [Check("Git", "ok", output.decode("utf-8", "replace").strip().removeprefix("git version "))]


async def check_docker() -> list[Check]:
    if not shutil.which("docker"):
        advice = "Install Docker from https://docs.docker.com/get-started/get-docker/ and start it."
        return [Check("Docker", "problem", "not installed, or not on your PATH", advice)]
    try:
        async with asyncio.timeout(SECONDS):
            found = await docker_ok("info", "--format", "{{.ServerVersion}} {{.OSType}} {{.MemTotal}}")
            missing = [
                tag
                for tag in (firewall_tag(), sandbox_tag())
                if (await docker("image", "inspect", tag)).exit_code != 0
            ]
    except TimeoutError:
        return [Check("Docker", "problem", "installed, but it doesn't answer", "Restart Docker.")]
    except (UserError, RuntimeError, OSError) as error:
        return [_docker_failed(str(error))]
    server, system, memory = [*found.split(), "", "", ""][:3]
    if system != "linux":
        advice = "Switch Docker to Linux containers."
        return [Check("Docker", "problem", f"{server}, but it runs {system or 'unknown'} containers", advice)]
    checks = [Check("Docker", "ok", f"{server}, running"), *_docker_memory(memory)]
    if missing:
        advice = (
            f"The first run builds it. That needs the internet, about {IMAGE_GB} GB of disk space and "
            "a few minutes."
        )
        return [*checks, Check("Image", "note", "not built yet", advice)]
    return [*checks, Check("Image", "ok", "built")]


def _docker_failed(error: str) -> Check:
    if "permission denied" in error.lower():
        advice = "See https://docs.docker.com/engine/install/linux-postinstall/ and what it says about risks."
        return Check("Docker", "problem", "installed, but you may not use it", advice)
    if "not running" in error:
        return Check("Docker", "problem", "installed, but not running", "Start Docker, then try again.")
    return Check("Docker", "problem", "it doesn't work", error.strip().splitlines()[0][:300])


def _docker_memory(total: str) -> list[Check]:
    if not total.isdecimal() or int(total) == 0:
        return []
    found = f"{int(total) / GIB:.1f} GB for containers"
    if int(total) < DOCKER_GIB * GIB:
        advice = "Give Docker 4 GB or more. With less, large projects may run out of memory."
        return [Check("Docker memory", "note", found, advice)]
    return [Check("Docker memory", "ok", found)]


async def check_ollama(
    base_url: str, model: str, transport: httpx2.AsyncBaseTransport | None = None
) -> list[Check]:
    root = re.sub(r"/v1/?$", "", base_url)
    client = httpx2.AsyncClient(base_url=root, timeout=SECONDS, trust_env=False, transport=transport)
    async with client:
        try:
            server = await client.get("/api/version")
        except httpx2.HTTPError:
            return [_no_ollama(root), *_refused_by_name(model)]
        try:
            running = str(server.raise_for_status().json()["version"])
            listed = (await client.get("/api/tags")).raise_for_status().json()["models"]
            names = [str(entry["name"]) for entry in listed]
            # Without the copies that prepare_ollama() made of another model's settings.
            names = sorted(name for name in names if not name.startswith("newcomer-"))
            shown = await asyncio.gather(*(_show(client, name) for name in names))
            details = dict(zip(names, shown, strict=True))
        except (httpx2.HTTPError, ValueError, KeyError, TypeError):
            advice = "Newcomer can use it, but can't check its models or whether it passes requests on."
            return [Check("Ollama", "note", f"the server at {root} doesn't answer like Ollama", advice)]
        cloud = await cloud_is_on(client)
    return [Check("Ollama", "ok", f"{running}, running"), *_models(model, details), _cloud(cloud, details)]


async def _show(client: httpx2.AsyncClient, name: str) -> dict[str, Any]:
    answer = await client.post("/api/show", json={"model": name})
    shown = answer.json() if answer.is_success else {}
    return shown if isinstance(shown, dict) else {}


def _no_ollama(root: str) -> Check:
    if shutil.which("ollama"):
        return Check("Ollama", "problem", f"not running at {root}", "Start it with: ollama serve")
    advice = "Install it from https://ollama.com/download and start it."
    return Check("Ollama", "problem", f"not running at {root}, and no ollama command found", advice)


def _refused_by_name(model: str) -> list[Check]:
    if not runs_in_cloud(model, {}):
        return []
    return [Check("Model", "problem", f"{model} runs in Ollama's cloud", "Choose one that runs here.")]


def _models(wanted: str, details: dict[str, dict[str, Any]]) -> list[Check]:
    if refused := _refused_by_name(wanted):
        return refused
    usable = [
        name
        for name, shown in details.items()
        if not runs_in_cloud(name, shown) and "tools" in shown.get("capabilities", ["tools"])
    ]
    full = wanted if ":" in wanted.rsplit("/", 1)[-1] else f"{wanted}:latest"
    others = [name for name in usable if name != full]
    also = f"Also usable, with --model: {', '.join(others)}" if others else ""
    if full in usable:
        return [Check("Model", "ok", wanted, also)]
    if full in details:
        cloud = runs_in_cloud(full, details[full])
        reason = (
            "runs in Ollama's cloud, so it is refused" if cloud else "can't use tools, which Newcomer needs"
        )
        return [Check("Model", "problem", f"{wanted} {reason}", also or "Choose another model.")]
    download = f"Download it with: ollama pull {wanted}"
    if also:
        download += f"\n{also}"
    return [Check("Model", "problem", f"{wanted} is not installed", download)]


def _cloud(on: bool | None, details: dict[str, dict[str, Any]]) -> Check:
    refused = [name for name, shown in details.items() if runs_in_cloud(name, shown)]
    names = f" Refused: {', '.join(refused)}." if refused else ""
    if on is False:
        return Check("Cloud models", "ok", f"turned off in Ollama{names and f'.{names}'}")
    found = "turned on in Ollama" if on else "Ollama doesn't say if they are turned off"
    advice = "Newcomer refuses them. To turn them off in Ollama too, start it with OLLAMA_NO_CLOUD=1"
    return Check("Cloud models", "note", f"{found}.{names}", advice)


def check_memory(total: int | None = None) -> Check:
    """All of it. How much is free changes by the second, and macOS doesn't say it in a simple way."""
    try:
        total = total or os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    except (ValueError, OSError):
        return Check("Memory", "note", "unknown", f"{COMPUTER_GIB} GB or more is recommended.")
    found = f"{total / GIB:.0f} GB in this computer"
    if total < COMPUTER_GIB * GIB * 0.95:  # Linux doesn't count what its kernel keeps
        advice = f"The default model and Docker together need about {COMPUTER_GIB} GB. Try a smaller model."
        return Check("Memory", "note", found, advice)
    return Check("Memory", "ok", found)


def check_disk(folder: Path, free: int | None = None) -> Check:
    try:
        free = shutil.disk_usage(folder).free if free is None else free
    except OSError:
        return Check("Disk space", "note", "unknown")
    found = f"{free / GB:.0f} GB free in your home folder"
    if free < (IMAGE_GB + SPARE_GB) * GB:
        advice = (
            f"The image needs about {IMAGE_GB} GB, each run some more, and the default model {MODEL_GB} GB. "
            "Docker may have a limit of its own."
        )
        return Check("Disk space", "note", found, advice)
    return Check("Disk space", "ok", found)
