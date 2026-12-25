"""Runs the dashboard's real server for a test, and talks to it like a browser."""

import asyncio
import json
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx2

from newcomer.web.app import Settings
from newcomer.web.diagnostics import Model, ModelServer
from newcomer.web.jobs import Jobs, ModelOpener
from newcomer.web.security import Access
from newcomer.web.server import listen, make_server

MODEL = "fake:1b"


async def fake_models(url: str) -> ModelServer:
    names = {MODEL: True, "no-tools:1b": False}
    models = [
        Model(name=n, size_bytes=1, parameters="1B", quantization="", tools=t) for n, t in names.items()
    ]
    return ModelServer(url=url, available=True, version="1", models=tuple(models))


def no_model(name: str) -> Any:
    raise AssertionError("no model should be opened")


@dataclass
class Dashboard:
    port: int
    access: Access
    jobs: Jobs
    client: httpx2.Client
    """With the key and the origin of the real page."""
    stop: Callable[[], None]

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def stranger(self, **headers: str) -> httpx2.Client:
        """Without the key."""
        return httpx2.Client(base_url=self.url, headers=headers, trust_env=False)

    def start(self, repo: Path, command: str, mode: str = "reproduce", **more: Any) -> httpx2.Response:
        asked = {"path": str(repo), "command": command, "mode": mode, **more}
        if mode != "reproduce":
            asked.setdefault("model", MODEL)
        return self.client.post("/api/investigations", json=asked)

    def messages(
        self, investigation: str | None = None, after: int = 0, headers: Mapping[str, str] | None = None
    ) -> Iterator[tuple[str, str, Any]]:
        """Event name, id and data, for as long as the caller wants."""
        query = {"after": after} | ({"investigation": investigation} if investigation else {})
        with self.client.stream("GET", "/api/stream", params=query, headers=headers, timeout=60) as response:
            assert response.status_code == 200
            assert response.headers["content-type"].startswith("text/event-stream")
            fields: dict[str, str] = {}
            for line in response.iter_lines():
                if line and not line.startswith(":"):
                    name, _, value = line.partition(": ")
                    fields[name] = value
                elif "event" in fields:
                    yield fields["event"], fields.get("id", ""), json.loads(fields["data"])
                    fields = {}

    def wait(self, what: Callable[[dict[str, Any]], bool], seconds: float = 60) -> dict[str, Any]:
        """Until the job is as asked."""
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            job = self.jobs.view()
            if job and what(found := job.model_dump(mode="json")):
                return found
            time.sleep(0.02)
        raise AssertionError(f"never happened: {self.jobs.view()}")


@contextmanager
def dashboard(
    database: Path, open_model: ModelOpener = no_model, static: Path | None = None
) -> Iterator[Dashboard]:
    settings = Settings(
        database, "http://127.0.0.1:1/v1", open_model, static or database.parent / "static", fake_models
    )
    with listen(0) as listener:
        port = listener.getsockname()[1]
        access = Access(port)
        server, jobs = make_server(settings, access)
        thread = threading.Thread(target=lambda: asyncio.run(server.serve(sockets=[listener])))
        thread.start()

        def stop() -> None:
            jobs.closing = True
            server.should_exit = True
            thread.join(60)
            assert not thread.is_alive(), "the server never stopped"

        try:
            while not server.started and thread.is_alive():
                time.sleep(0.01)
            with httpx2.Client(
                base_url=f"http://127.0.0.1:{port}",
                headers={
                    "Origin": f"http://127.0.0.1:{port}",
                    "Authorization": f"Bearer {access.key}",
                },
                trust_env=False,
                timeout=30,
            ) as client:
                yield Dashboard(port, access, jobs, client, stop)
        finally:
            stop()
