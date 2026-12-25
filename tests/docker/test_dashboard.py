"""Investigations started from the dashboard, in real containers, with a fake model."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx2

from newcomer.investigate.store import EventStore
from newcomer.models.types import Provider
from tests.docker.test_repair import FAILING, FILES, attempt, claim, suspect
from tests.fakes import FakeProvider
from tests.helpers import container_exists, git, make_repo
from tests.web import MODEL, Dashboard, dashboard


def opener(provider: FakeProvider) -> Any:
    @asynccontextmanager
    async def open_model(name: str) -> AsyncIterator[Provider]:
        assert name == MODEL
        await asyncio.sleep(0)
        yield provider

    return open_model


def containers(database: Path, name: str) -> list[str]:
    with EventStore(database) as store:
        return [str(event.data["container"]) for event in store.events(name) if "container" in event.data]


def begin(server: Dashboard, repo: Path, **more: Any) -> str:
    answer = server.start(repo, FAILING, setup=[], **more)
    assert answer.status_code == 202, answer.text
    return str(server.wait(lambda job: job["investigation_id"] is not None)["investigation_id"])


def test_a_repair_from_the_form_to_the_download(tmp_path: Path) -> None:
    root, database = make_repo(tmp_path / "prices", FILES), tmp_path / "db"
    before = git(root, "status", "--porcelain")
    model = FakeProvider(suspect(), attempt("tax=0", "tax=1"), claim())
    with dashboard(database, opener(model)) as server:
        name = begin(server, root, mode="repair", regression=["python -m unittest"])
        seen, stages = [], set()
        for kind, _, data in server.messages(name):  # live, while the containers run
            if kind == "record":
                seen.append(data["seq"])
                if data["type"] in ("run_started", "experiment_started", "verification_started"):
                    detail = server.client.get(f"/api/investigations/{name}").json()
                    stages |= {stage["name"] for stage in detail["stages"] if stage["state"] == "active"}
            if kind == "complete":
                break
        server.wait(lambda job: job["state"] == "finished")
        assert seen == list(range(1, len(seen) + 1))
        assert stages == {"reproduce", "diagnose", "verify"}

        detail = server.client.get(f"/api/investigations/{name}").json()
        assert detail["summary"]["result"]["status"] == "verified" and detail["summary"]["mode"] == "repair"
        assert detail["agents"][0]["turns"] == 3 and detail["summary"]["tokens"] == 330
        assert {one["kind"] for one in detail["sandboxes"]} == {
            "run", "preparation", "control", "experiment", "baseline", "verification",
        }  # fmt: skip
        assert all(one["ended_at"] for one in detail["sandboxes"])
        fix = detail["accepted_repair"]
        patch = server.client.get(f"/api/investigations/{name}/repairs/{fix}/patch/download").content

    assert git(root, "status", "--porcelain") == before, "the user's files are never touched"
    (tmp_path / "it.patch").write_bytes(patch)
    git(root, "apply", str(tmp_path / "it.patch"))
    assert "tax=1" in (root / "price.py").read_text()
    assert not any(container_exists(one) for one in containers(database, name))


def test_cancelling_removes_the_containers(tmp_path: Path) -> None:
    files = {"wait.py": "import time\nprint('READY', flush=True)\ntime.sleep(300)\n"}
    root, database = make_repo(tmp_path / "waits", files), tmp_path / "db"
    with dashboard(database) as server:
        assert server.start(root, "python wait.py", setup=[]).status_code == 202
        job = server.wait(lambda job: job["investigation_id"] is not None)
        name = job["investigation_id"]
        for kind, _, data in server.messages(name):
            if kind == "record" and data["type"] == "command_started":
                break
        started = containers(database, name)
        assert started and any(container_exists(one) for one in started)
        assert server.client.post(f"/api/jobs/{job['id']}/cancel", json={}).status_code == 202
        server.wait(lambda job: job["state"] == "cancelled")
        assert not any(container_exists(one) for one in containers(database, name))
        (summary,) = server.client.get("/api/investigations").json()
        assert summary["result"]["status"] == "cancelled"


def test_stopping_the_server_removes_the_containers(tmp_path: Path) -> None:
    files = {"wait.py": "import time\ntime.sleep(300)\n"}
    root, database = make_repo(tmp_path / "waits", files), tmp_path / "db"
    with dashboard(database) as server:
        server.start(root, "python wait.py", setup=[])
        name = server.wait(lambda job: job["investigation_id"] is not None)["investigation_id"]
        next(
            1 for kind, _, data in server.messages(name) if kind == "record" and data["type"] == "run_started"
        )
        server.stop()
        found = containers(database, name)
        assert found and not any(container_exists(one) for one in found)


def test_the_real_diagnostics_find_docker(tmp_path: Path) -> None:
    with dashboard(tmp_path / "db") as server:
        answer: httpx2.Response = server.client.get("/api/diagnostics")
        found = answer.json()
    assert found["docker"]["available"] and found["docker"]["memory_mb"] > 0
    assert found["git"]["available"] and not found["ollama"]["available"]
