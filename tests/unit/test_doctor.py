import asyncio
import json
from pathlib import Path
from typing import Any

import httpx2
import pytest

from newcomer import doctor as module
from newcomer.cli import main
from newcomer.doctor import Check, check_disk, check_docker, check_memory, check_ollama, check_python, render
from newcomer.errors import UserError
from newcomer.sandbox.docker_cli import DockerResult

URL = "http://127.0.0.1:11434/v1"
MODEL = "qwen3.5:9b"
LOCAL: dict[str, Any] = {"capabilities": ["completion", "tools"]}


def ollama(
    models: dict[str, dict[str, Any]], model: str = MODEL, disabled: bool | None = True
) -> dict[str, Check]:
    asked = []

    def answer(request: httpx2.Request) -> httpx2.Response:
        asked.append(request.url.path)
        match request.url.path:
            case "/api/version":
                return httpx2.Response(200, json={"version": "0.40.25"})
            case "/api/tags":
                return httpx2.Response(200, json={"models": [{"name": name} for name in models]})
            case "/api/show":
                return httpx2.Response(200, json=models[json.loads(request.content)["model"]])
            case "/api/status" if disabled is not None:
                return httpx2.Response(200, json={"cloud": {"disabled": disabled}})
        return httpx2.Response(404)

    checks = asyncio.run(check_ollama(URL, model, httpx2.MockTransport(answer)))
    assert set(asked) <= {"/api/version", "/api/tags", "/api/show", "/api/status"}, "it only looks"
    return {check.name: check for check in checks}


def test_an_installed_model_is_found_and_others_are_named() -> None:
    found = ollama({MODEL: LOCAL, "newcomer-qwen3.5-9b-32768:latest": LOCAL, "other:7b": LOCAL})
    assert {check.status for check in found.values()} == {"ok"}
    assert found["Model"].advice == "Also usable, with --model: other:7b"
    assert ollama({"other:latest": LOCAL}, "other")["Model"].status == "ok"


def test_a_missing_model_says_how_to_get_it() -> None:
    model = ollama({"old:7b": {"capabilities": ["completion"]}})["Model"]
    assert (model.status, model.advice) == ("problem", f"Download it with: ollama pull {MODEL}")
    unable = ollama({"old:7b": {"capabilities": ["completion"]}}, "old:7b")["Model"]
    assert unable.status == "problem" and "can't use tools" in unable.found


def test_cloud_models_are_refused_and_not_suggested() -> None:
    models = {MODEL: LOCAL, "hidden:1b": LOCAL | {"remote_host": "https://ollama.com"}, "gemma4:cloud": LOCAL}
    found = ollama(models, disabled=False)
    assert found["Model"].advice == ""
    assert found["Cloud models"].status == "note" and "OLLAMA_NO_CLOUD=1" in found["Cloud models"].advice
    assert "Refused: gemma4:cloud, hidden:1b." in found["Cloud models"].found
    for name in ("hidden:1b", "gemma4:cloud"):
        assert ollama(models, name)["Model"].status == "problem"
    assert "doesn't say" in ollama(models, disabled=None)["Cloud models"].found


def test_without_ollama(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("refused")

    transport = httpx2.MockTransport(refuse)
    for command, advice in (("/bin/ollama", "ollama serve"), (None, "ollama.com/download")):
        monkeypatch.setattr("shutil.which", lambda name, found=command: found)
        (check,) = asyncio.run(check_ollama(URL, MODEL, transport))
        assert check.status == "problem" and advice in check.advice
    assert len(asyncio.run(check_ollama(URL, "gemma4:cloud", transport))) == 2


def test_another_model_server_is_only_a_note() -> None:
    transport = httpx2.MockTransport(lambda request: httpx2.Response(404))
    (check,) = asyncio.run(check_ollama(URL, MODEL, transport))
    assert check.status == "note" and "can't check" in check.advice


def docker_says(monkeypatch: pytest.MonkeyPatch, info: str | Exception, image: int = 0) -> list[Check]:
    asked = []

    async def fake_ok(*args: str) -> str:
        asked.append(args[0])
        if isinstance(info, Exception):
            raise info
        return info

    async def fake(*args: str) -> DockerResult:
        asked.append(" ".join(args[:2]))
        return DockerResult(image)

    monkeypatch.setattr("shutil.which", lambda name: f"/bin/{name}")
    monkeypatch.setattr(module, "docker_ok", fake_ok)
    monkeypatch.setattr(module, "docker", fake)
    checks = asyncio.run(check_docker())
    assert set(asked) <= {"info", "image inspect"}, "nothing is built"
    return checks


def test_docker(monkeypatch: pytest.MonkeyPatch) -> None:
    ready = docker_says(monkeypatch, "29.1 linux 8000000000")
    assert [check.status for check in ready] == ["ok", "ok", "ok"]
    small = docker_says(monkeypatch, "29.1 linux 2000000000", image=1)
    assert [check.status for check in small] == ["ok", "note", "note"]
    assert "first run builds it" in small[-1].advice


@pytest.mark.parametrize(
    ("answer", "says"),
    [
        (UserError("Docker is installed but not running. Start it and try again."), "Start Docker"),
        (RuntimeError("docker info failed: permission denied while connecting"), "linux-postinstall"),
        (RuntimeError("docker info failed: odd"), "odd"),
        (TimeoutError(), "Restart Docker"),
        ("29.1 windows 8000000000", "Linux containers"),
    ],
)
def test_docker_that_can_not_be_used(
    monkeypatch: pytest.MonkeyPatch, answer: str | Exception, says: str
) -> None:
    (check,) = docker_says(monkeypatch, answer)
    assert check.status == "problem" and says in check.advice


def test_docker_that_is_not_installed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("shutil.which", lambda name: None)
    (check,) = asyncio.run(check_docker())
    assert check.status == "problem" and "docs.docker.com" in check.advice


def test_python_memory_and_disk() -> None:
    assert check_python((3, 10)).status == "problem" and check_python((3, 11)).status == "ok"
    assert check_memory(8 * 1024**3).status == "note" and check_memory(18 * 1024**3).status == "ok"
    assert check_disk(Path("/"), 3 * 1000**3).status == "note"
    assert check_disk(Path("/"), 60 * 1000**3).status == "ok"


def test_the_exit_code_and_the_last_line(
    monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    async def checks(*_: object) -> list[Check]:
        return [Check("Docker", "problem", "not running", "Start it.")]

    async def fine(*_: object) -> list[Check]:
        return [Check("Docker", "note", "small")]

    for name in ("check_git", "check_docker", "check_ollama"):
        monkeypatch.setattr(module, name, fine)
    assert main(["doctor"]) == 0 and capfd.readouterr().out.endswith("\nReady.\n")
    monkeypatch.setattr(module, "check_docker", checks)
    assert main(["doctor"]) == 1 and "Not ready: Docker." in capfd.readouterr().out
    assert main(["doctor", "--base-url", "https://example.com/v1"]) == 2


def test_a_missing_model_does_not_stop_everything() -> None:
    assert "--run" in render([Check("Model", "problem", "x")])
    assert "--run" not in render([Check("Model", "problem", "x"), Check("Docker", "problem", "x")])
