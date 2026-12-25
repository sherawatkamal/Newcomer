"""The API of the dashboard, and its pages. It starts and reads investigations; the engine runs them."""

import asyncio
import sqlite3
import traceback
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi import Path as PathNumber
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.exceptions import HTTPException as StarletteHTTPException

from newcomer.errors import UserError
from newcomer.investigate.running import BusyError
from newcomer.investigate.schemas import Event, Investigation, Patch, RepairState
from newcomer.investigate.store import EventStore, read_investigation
from newcomer.redact import redact
from newcomer.terminal import log
from newcomer.web.diagnostics import Diagnostics, ModelServer, check_ollama, diagnose_computer
from newcomer.web.jobs import Jobs, JobView, ModelOpener
from newcomer.web.patches import (
    PatchView,
    find_candidate,
    is_accepted,
    needs_acknowledgement,
    read_patch,
    view_patch,
)
from newcomer.web.requests import NewInvestigation, Repository, RepositoryReport, check_repository
from newcomer.web.security import Access, Guard
from newcomer.web.stream import stream
from newcomer.web.views import Detail, Reader, Summary

STATIC = Path(__file__).parent / "static"
MAX_LINES = 1000
MAX_LINE_LENGTH = 2000

MAX_NUMBER = 10**9
"""Far more than there can be, and still a number that SQLite takes."""
LastEventId = Annotated[int, Query(ge=0, le=MAX_NUMBER)]


class OutputView(BaseModel):
    """Part of a saved output. It was redacted when it was saved."""

    id: str
    first_line: int
    total_lines: int
    lines: tuple[str, ...]


@dataclass(frozen=True)
class Settings:
    database: Path
    base_url: str
    open_model: ModelOpener
    static: Path = STATIC
    check_models: Callable[[str], Awaitable[ModelServer]] = check_ollama


def make_app(settings: Settings, access: Access) -> FastAPI:
    jobs = Jobs(settings.database, settings.open_model)
    readers: list[Reader] = []

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        with EventStore(settings.database) as store:
            readers.append(Reader(store, jobs))
            try:
                yield
            finally:
                await jobs.close()

    # No page of API docs: it would load scripts from another server.
    app = FastAPI(
        title="Newcomer", openapi_url=None, docs_url=None, redoc_url=None, lifespan=lifespan,
        telemetry={"auto_configure": False, "tracing": False, "metrics": False, "logs": False},
    )  # fmt: skip
    app.state.jobs = jobs
    app.add_middleware(Guard, access=access)
    _add_error_handlers(app)

    def known(investigation_id: str) -> Reader:
        if not readers[0].exists(investigation_id):
            raise HTTPException(404, "There is no such investigation.")
        return readers[0]

    def read(investigation_id: str) -> Investigation:
        return read_investigation(known(investigation_id).store, investigation_id)

    def patch_of(investigation_id: str, candidate_id: str) -> tuple[Investigation, RepairState, Patch, bytes]:
        investigation = read(investigation_id)
        found = find_candidate(investigation, candidate_id)
        if not found:
            raise HTTPException(404, "There is no such patch.")
        state, patch = found
        return (
            investigation,
            state,
            patch,
            read_patch(settings.database, investigation_id, candidate_id, patch),
        )

    @app.get("/open", include_in_schema=False)
    async def open_page(token: str = "") -> Response:
        if not access.fits(token):
            raise HTTPException(401, "This link is no longer valid. Use the one that newcomer serve printed.")
        response = RedirectResponse("/", 303)
        response.set_cookie(access.cookie, access.token, httponly=True, samesite="strict", path="/")
        return response

    @app.get("/api/investigations")
    async def list_investigations() -> list[Summary]:
        return readers[0].summaries()

    @app.post("/api/investigations", status_code=202)
    async def create_investigation(asked: NewInvestigation) -> JobView:
        jobs.check_free()
        repository = await asyncio.to_thread(check_repository, asked)
        if asked.setup is None and repository.setup is None:
            raise HTTPException(
                422, f"{repository.setup_note} Give the setup commands, or choose to run none."
            )
        if asked.mode != "reproduce":
            server = await settings.check_models(settings.base_url)
            if not server.available:
                raise HTTPException(422, server.problem)
            model = next((one for one in server.models if one.name == asked.model), None)
            if model is None:
                raise HTTPException(422, f"{asked.model} is not a model that Ollama runs on this computer.")
            if model.tools is False:
                raise HTTPException(422, f"{asked.model} can't use tools, which Newcomer needs.")
        return jobs.start(asked)

    @app.get("/api/investigations/{investigation_id}")
    async def get_investigation(investigation_id: str) -> Detail:
        return known(investigation_id).detail(investigation_id)

    @app.get("/api/investigations/{investigation_id}/events/{seq}")
    async def get_event(investigation_id: str, seq: Annotated[int, PathNumber(ge=1, le=MAX_NUMBER)]) -> Event:
        events = known(investigation_id).store.events(investigation_id, seq - 1)
        if not events or events[0].seq != seq:
            raise HTTPException(404, "There is no such event.")
        return events[0]

    @app.get("/api/investigations/{investigation_id}/outputs/{execution_id}")
    async def get_output(
        investigation_id: str, execution_id: str, first_line: Annotated[int | None, Query(ge=1)] = None
    ) -> OutputView:
        """The end of the output, unless a first line is given."""
        text = known(investigation_id).store.output(investigation_id, execution_id)
        if text is None:
            raise HTTPException(404, "There is no such output.")
        lines = text.removesuffix("\n").split("\n") if text else []
        first = first_line or max(1, len(lines) - MAX_LINES + 1)
        shown = [
            line if len(line) <= MAX_LINE_LENGTH else f"{line[:MAX_LINE_LENGTH]} [... shortened]"
            for line in lines[first - 1 : first - 1 + MAX_LINES]
        ]
        return OutputView(id=execution_id, first_line=first, total_lines=len(lines), lines=tuple(shown))

    @app.get("/api/investigations/{investigation_id}/repairs/{candidate_id}/patch")
    async def get_patch(investigation_id: str, candidate_id: str) -> PatchView:
        """Also for a rejected repair, so that the rejection can be understood."""
        return view_patch(*patch_of(investigation_id, candidate_id))

    @app.get("/api/investigations/{investigation_id}/repairs/{candidate_id}/patch/download")
    async def download_patch(
        investigation_id: str, candidate_id: str, acknowledged: bool = False
    ) -> Response:
        """Only what the verifier accepted, byte for byte. Nothing here ever applies a patch."""
        found, state, patch, content = patch_of(investigation_id, candidate_id)
        if not is_accepted(state):
            raise HTTPException(403, "The verifier did not accept this patch.")
        if needs_acknowledgement(found, state, patch) and not acknowledged:
            raise HTTPException(409, "This patch needs your review. Confirm that you know its limits.")
        return Response(
            content,
            media_type="application/octet-stream",
            # A checked name: letters, digits and dashes only.
            headers={"Content-Disposition": f'attachment; filename="{patch.file}"'},
        )

    @app.post("/api/jobs/{job_id}/cancel", status_code=202)
    async def cancel_job(job_id: str) -> JobView:
        job = jobs.cancel(job_id)
        if job is None:
            raise HTTPException(404, "There is no such job.")
        return job

    @app.get("/api/stream")
    async def get_stream(
        request: Request, investigation: str | None = None, after: LastEventId = 0
    ) -> StreamingResponse:
        if investigation is not None:
            known(investigation)
        # A browser that reconnects says what it saw last. The address still has the old number.
        last = request.headers.get("last-event-id", "")
        if last.isdecimal() and len(last) < 10:
            after = int(last)
        return StreamingResponse(
            stream(readers[0], jobs, investigation, after, request.is_disconnected),
            media_type="text/event-stream",
            headers={"X-Accel-Buffering": "no"},
        )

    @app.post("/api/repositories/check")
    async def post_repository(asked: Repository) -> RepositoryReport:
        return await asyncio.to_thread(check_repository, asked)

    @app.get("/api/diagnostics")
    async def get_diagnostics() -> Diagnostics:
        return await diagnose_computer(settings.base_url, settings.database)

    @app.get("/api/{path:path}", include_in_schema=False)
    async def no_such_api(path: str) -> Response:
        raise HTTPException(404, "There is no such address.")

    _add_pages(app, settings.static)
    return app


def _add_pages(app: FastAPI, static: Path) -> None:
    index = static / "index.html"
    if index.is_file():
        app.mount("/assets", StaticFiles(directory=static / "assets"))

    @app.get("/favicon.svg", include_in_schema=False)
    async def favicon() -> Response:
        if not index.is_file():
            raise HTTPException(404, "The pages were not built.")
        return FileResponse(static / "favicon.svg")

    @app.get("/{path:path}", include_in_schema=False)
    async def page(path: str) -> Response:
        """The page itself reads the address."""
        if not index.is_file():
            raise HTTPException(503, "The pages were not built. In dashboard/, run: npm ci && npm run build")
        return FileResponse(index)


def _add_error_handlers(app: FastAPI) -> None:
    """Every error has the same form. Only expected ones say what happened."""

    def answer(status: int, text: str, fields: dict[str, str] | None = None) -> JSONResponse:
        return JSONResponse({"error": redact(text), "fields": fields or {}}, status)

    @app.exception_handler(StarletteHTTPException)
    async def http_error(_: Request, error: StarletteHTTPException) -> Response:
        return answer(error.status_code, str(error.detail))

    @app.exception_handler(UserError)
    async def user_error(_: Request, error: UserError) -> Response:
        return answer(422, str(error))

    @app.exception_handler(BusyError)
    async def busy(_: Request, error: BusyError) -> Response:
        return answer(409, str(error))

    @app.exception_handler(RequestValidationError)
    async def invalid(_: Request, error: RequestValidationError) -> Response:
        fields: dict[str, str] = {}
        for part in error.errors():
            place = ".".join(str(step) for step in part["loc"] if step != "body")
            fields.setdefault(place, str(part["msg"]).removeprefix("Value error, "))
        text = "; ".join(f"{place}: {why}" if place else why for place, why in fields.items())
        return answer(422, text, fields)

    @app.exception_handler(sqlite3.Error)
    async def database_error(_: Request, error: sqlite3.Error) -> Response:
        return answer(503, f"The database can't be read: {error}")

    @app.exception_handler(Exception)
    async def unexpected(_: Request, error: Exception) -> Response:
        log(redact("".join(traceback.format_exception(error)).rstrip()))
        return answer(500, "Something in Newcomer broke. The terminal shows what.")
