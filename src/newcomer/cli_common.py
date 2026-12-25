"""What the commands of the command line have in common."""

import argparse
import asyncio
import math
import signal

from newcomer.sandbox.types import SandboxLimits
from newcomer.terminal import log

EXIT_ERROR = 2
EXIT_OUTPUT_CLOSED = 128 + signal.SIGPIPE


class StopOnSignals:
    """Turns Ctrl+C and friends into a cancel, so cleanup code always gets to run."""

    def __init__(self) -> None:
        self.exit_code: int | None = None
        self._task = asyncio.current_task()
        for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            asyncio.get_running_loop().add_signal_handler(number, self._stop, number)

    def _stop(self, number: signal.Signals) -> None:
        if self.exit_code is not None:
            log("Still removing the container, please wait")
            return
        self.exit_code = 128 + number
        log(f"{number.name}: stopping and removing the container")
        if self._task:
            self._task.cancel()


DEFAULTS = SandboxLimits()


def add_limits(parser: argparse.ArgumentParser) -> None:
    """The limits of each container."""
    parser.add_argument(
        "--cpus", metavar="N", type=positive_float, default=DEFAULTS.cpus, help="default %(default)s"
    )
    parser.add_argument(
        "--memory",
        metavar="MB",
        type=positive_int,
        default=None,
        help="default: 65%% of what Docker has, up to 4096",
    )
    parser.add_argument(
        "--processes", metavar="N", type=positive_int, default=DEFAULTS.processes, help="default %(default)s"
    )
    parser.add_argument(
        "--disk",
        metavar="MB",
        type=positive_int,
        default=DEFAULTS.disk_mb,
        help="checked every few seconds (default %(default)s)",
    )


def positive_float(text: str) -> float:
    try:
        number = float(text)
    except ValueError:
        number = math.nan
    if not (math.isfinite(number) and number > 0):
        raise argparse.ArgumentTypeError(f'must be a positive number, got "{text}"')
    return number


def positive_int(text: str) -> int:
    if not text.isdecimal() or int(text) == 0:
        raise argparse.ArgumentTypeError(f'must be a positive whole number, got "{text}"')
    return int(text)
