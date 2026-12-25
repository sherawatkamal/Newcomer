"""Runs the server until it is told to stop, and then waits until every container is gone."""

import asyncio
import signal
import socket
import webbrowser
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import uvicorn

from newcomer.errors import UserError
from newcomer.terminal import log
from newcomer.web.app import Settings, make_app
from newcomer.web.jobs import Jobs, ollama_opener
from newcomer.web.security import Access

HOST = "127.0.0.1"


class Server(uvicorn.Server):
    """Without uvicorn's own signal handling: its second Ctrl+C would skip the cleanup."""

    @contextmanager
    def capture_signals(self) -> Iterator[None]:
        yield


def make_server(settings: Settings, access: Access) -> tuple[Server, Jobs]:
    app = make_app(settings, access)
    config = uvicorn.Config(
        app, log_level="warning", access_log=False, server_header=False, lifespan="on",
        proxy_headers=False, timeout_graceful_shutdown=5,
    )  # fmt: skip
    return Server(config), app.state.jobs


def listen(port: int) -> socket.socket:
    """Only on this computer. There is no option for anything else."""
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        listener.bind((HOST, port))
        listener.listen()  # Linux lets two programs bind the same port until one of them listens.
    except OSError as error:
        listener.close()
        raise UserError(f"Can't use port {port}: {error.strerror}. Choose another with --port.") from None
    return listener


def run_server(port: int, database: Path, base_url: str, *, open_browser: bool) -> int:
    settings = Settings(database.expanduser().absolute(), base_url, ollama_opener(base_url))
    with listen(port) as listener:
        return asyncio.run(_run(listener, settings, open_browser=open_browser))


async def _run(listener: socket.socket, settings: Settings, *, open_browser: bool) -> int:
    port = listener.getsockname()[1]
    access = Access(port)
    server, jobs = make_server(settings, access)
    code = 0

    def stop(number: signal.Signals) -> None:
        nonlocal code
        if code:
            log("Still stopping and removing containers, please wait")
            return
        code = 128 + number
        log(f"{number.name}: stopping")
        jobs.closing = True  # ends the open streams
        server.should_exit = True

    for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        asyncio.get_running_loop().add_signal_handler(number, stop, number)

    log(f"Dashboard: {access.link}")
    log("Only this link gives access. Stop with Ctrl+C.")
    opening = asyncio.create_task(asyncio.to_thread(webbrowser.open, access.link)) if open_browser else None
    await server.serve(sockets=[listener])
    if opening:
        await asyncio.wait({opening}, timeout=1)
    if not server.started:
        raise UserError("The dashboard could not start.")
    return code
