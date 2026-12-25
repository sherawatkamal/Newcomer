"""The one investigation that this server may run at a time. The engine does all of the work."""

import argparse
import asyncio
import secrets
import traceback
from collections import deque
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager, AsyncExitStack, ExitStack
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel

from newcomer.cli_common import open_model
from newcomer.errors import UserError
from newcomer.investigate.reproduce import reproduce
from newcomer.investigate.running import BusyError, only_one
from newcomer.investigate.store import EventStore
from newcomer.models.types import Provider
from newcomer.redact import redact, safe
from newcomer.terminal import clean, log
from newcomer.web.requests import Mode, NewInvestigation

JobState = Literal["starting", "running", "cancelling", "finished", "failed", "cancelled"]
ModelOpener = Callable[[str], AbstractAsyncContextManager[Provider]]

CONTEXT_TOKENS = 32768
REPLY_SECONDS = 300.0
MAX_LINES = 200


class JobView(BaseModel):
    """What the browser sees of a job."""

    id: str
    state: JobState
    active: bool
    mode: Mode
    repo: str
    command: str
    model: str | None
    started_at: datetime
    investigation_id: str | None
    message: str
    lines: tuple[str, ...]


@dataclass
class _Job:
    asked: NewInvestigation
    id: str = field(default_factory=lambda: secrets.token_hex(8))
    started_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    state: JobState = "starting"
    investigation_id: str | None = None
    message: str = ""
    """Why it failed, if Newcomer couldn't carry it out."""
    lines: deque[str] = field(default_factory=lambda: deque(maxlen=MAX_LINES))
    task: asyncio.Task[None] | None = None
    lock: ExitStack[bool | None] = field(default_factory=ExitStack)
    """Held until the containers are gone."""

    @property
    def active(self) -> bool:
        return self.state in ("starting", "running", "cancelling")

    def add_line(self, text: str) -> None:
        self.lines.append(redact(clean(text)))

    def started(self, investigation_id: str) -> None:
        self.investigation_id = investigation_id
        if self.state == "starting":
            self.state = "running"

    def ended(self, task: asyncio.Task[None]) -> None:
        if task.cancelled():  # so early that not even _run() had started
            self.state = "cancelled"
        self.lock.close()

    def view(self) -> JobView:
        asked = self.asked
        return JobView(
            id=self.id,
            state=self.state,
            active=self.active,
            mode=asked.mode,
            repo=safe(Path(asked.path).name),
            command=safe(asked.command),
            model=asked.model,
            started_at=self.started_at,
            investigation_id=self.investigation_id,
            message=self.message,
            lines=tuple(self.lines),
        )


class _WatchedStore(EventStore):
    """Tells the id of the investigation as soon as its first event is saved."""

    def __init__(self, path: Path, started: Callable[[str], None]) -> None:
        super().__init__(path)
        self._started = started

    def append(self, investigation_id: str, kind: str, data: dict[str, Any]) -> int:
        seq = super().append(investigation_id, kind, data)
        if seq == 1:
            self._started(investigation_id)
        return seq


def ollama_opener(base_url: str) -> ModelOpener:
    """The same model, with the same settings, as on the command line."""
    options = argparse.Namespace(
        base_url=base_url, context=CONTEXT_TOKENS, reply_timeout=REPLY_SECONDS, seed=1
    )
    return lambda model: open_model(options, model)


class Jobs:
    def __init__(self, database: Path, open_model: ModelOpener) -> None:
        self.database, self.open_model = database, open_model
        self.closing = False
        """Set when the server stops, so that open streams end."""
        self._last: _Job | None = None

    def view(self) -> JobView | None:
        """The active job, or the last one."""
        return self._last.view() if self._last else None

    def mode_of(self, investigation_id: str) -> Mode | None:
        """Only if this investigation is running here now."""
        job = self._last
        return job.asked.mode if job and job.active and job.investigation_id == investigation_id else None

    def check_free(self) -> None:
        if self.closing:
            raise BusyError("The server is stopping.")
        if self._last and self._last.active:
            raise BusyError("An investigation is already running. Wait for it, or cancel it first.")

    def start(self, asked: NewInvestigation) -> JobView:
        self.check_free()
        job = _Job(asked)
        job.lock.enter_context(only_one(self.database))
        self._last = job
        job.task = asyncio.create_task(self._run(job))
        job.task.add_done_callback(job.ended)
        return job.view()

    def cancel(self, job_id: str) -> JobView | None:
        """None if there is no such job. The containers are still being removed when this returns."""
        job = self._last
        if not job or job.id != job_id:
            return None
        # Once is enough: the engine finishes its cleanup, and nothing may hurry it.
        if job.task and job.state in ("starting", "running"):
            job.state = "cancelling"
            job.task.cancel()
        return job.view()

    async def close(self) -> None:
        """Returns only when the containers are gone."""
        self.closing = True
        if (job := self._last) and job.task:
            self.cancel(job.id)
            await asyncio.wait({job.task})

    async def _run(self, job: _Job) -> None:
        try:
            await self._investigate(job)
            job.state = "finished"
        except asyncio.CancelledError:
            job.state = "cancelled"
        except UserError as error:
            job.message, job.state = redact(clean(str(error))), "failed"
        except Exception as error:
            log(redact(traceback.format_exc().rstrip()))
            job.message = redact(clean(f"Newcomer itself failed: {error or type(error).__name__}"))
            job.state = "failed"
        finally:
            job.lock.close()  # in the same step as the state, so whoever sees that it ended can start another

    async def _investigate(self, job: _Job) -> None:
        asked, budgets = job.asked, job.asked.budgets
        async with AsyncExitStack() as stack:
            store = stack.enter_context(_WatchedStore(self.database, job.started))
            agent = None
            if asked.mode != "reproduce":
                assert asked.model
                job.add_line(f"Loading the model {asked.model}")
                agent = await stack.enter_async_context(self.open_model(asked.model))
            await reproduce(
                asked.path,
                asked.contract(),
                store,
                limits=budgets.sandbox(),
                log=job.add_line,
                budget=budgets.experiments(),
                at_once=budgets.at_once,
                agent=agent,
                agent_budget=budgets.agent(),
                repair_budget=budgets.repair() if asked.mode == "repair" else None,
            )
