"""Only one investigation at a time for each database, whoever started it: a terminal or the dashboard."""

import fcntl
import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from newcomer.errors import UserError


class BusyError(UserError):
    pass


@contextmanager
def only_one(database: Path) -> Iterator[None]:
    """Two at once would each take their full share of Docker's memory, and wait for the same model.

    The system releases the lock when the process ends, however it ends. The file stays: removing it
    could give the lock to two at once.
    """
    path = database.resolve()
    path = path.with_name(f"{path.name}.lock")
    try:
        # Python doesn't pass it on to the programs that it starts.
        descriptor = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    except OSError as error:
        raise UserError(f"Can't open {path}: {error.strerror}") from None
    try:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise BusyError(
                "Another investigation is running, in a terminal or a dashboard. "
                "Wait for it, or stop it first."
            ) from None
        except OSError as error:
            raise UserError(f"Can't lock {path}: {error.strerror}") from None
        yield
    finally:
        os.close(descriptor)
