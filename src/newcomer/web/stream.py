"""Server-sent events. The number of a saved event is its id, so a browser that reconnects misses nothing."""

import asyncio
import time
from collections.abc import AsyncIterator, Awaitable, Callable

from newcomer.web.jobs import Jobs
from newcomer.web.views import Reader, event_line

POLL_SECONDS = 0.25
"""Reading new rows of a local file is cheap, and this also shows what another Newcomer saves."""
HEARTBEAT_SECONDS = 10
RECONNECT_MS = 1000


def message(name: str, data: str, number: int | None = None) -> str:
    """`data` is JSON, so it has no line breaks."""
    identifier = f"id: {number}\n" if number is not None else ""
    return f"{identifier}event: {name}\ndata: {data}\n\n"


async def stream(
    reader: Reader,
    jobs: Jobs,
    investigation_id: str | None,
    after: int,
    is_gone: Callable[[], Awaitable[bool]],
) -> AsyncIterator[str]:
    """`job`: the active or last job, whenever it changes. `record`: each event of the investigation, in
    order. `complete`: its last event was sent."""
    yield f"retry: {RECONNECT_MS}\n\n"
    known_job, complete, last_sent = "", investigation_id is None, time.monotonic()
    while not jobs.closing and not await is_gone():
        parts = []
        job = jobs.view()
        if (now := job.model_dump_json() if job else "null") != known_job:
            known_job = now
            parts.append(message("job", now))
        if investigation_id and not complete:
            for event in reader.store.events(investigation_id, after):
                after = event.seq
                parts.append(message("record", event_line(event).model_dump_json(), event.seq))
                complete = event.type == "finished"
            if not complete and after:
                complete = reader.ended(investigation_id, after)
            if complete:
                parts.append(message("complete", str(after)))
        if not parts and time.monotonic() - last_sent > HEARTBEAT_SECONDS:
            parts.append(": still here\n\n")
        if parts:
            last_sent = time.monotonic()
            yield "".join(parts)
        await asyncio.sleep(POLL_SECONDS)
