import argparse
import asyncio
import math
import signal
import traceback
from collections.abc import Sequence

from newcomer.errors import UserError
from newcomer.sandbox.run_command import run_command_in_sandbox
from newcomer.sandbox.types import SandboxLimits
from newcomer.terminal import OutputClosedError, log, write_output

EXIT_ERROR = 2
EXIT_TIMEOUT = 124
EXIT_DISK_LIMIT = 125
EXIT_OUTPUT_CLOSED = 128 + signal.SIGPIPE

DEFAULTS = SandboxLimits()


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    try:
        if args.run is None:
            raise UserError("The README test isn't built yet. For now, pass --run. See --help.")
        return asyncio.run(_run(args))
    except UserError as error:
        log(str(error))
    except Exception:
        log(traceback.format_exc().rstrip())
    return EXIT_ERROR


async def _run(args: argparse.Namespace) -> int:
    limits = SandboxLimits(
        cpus=args.cpus,
        memory_mb=args.memory,
        processes=args.processes,
        disk_mb=args.disk,
        # Room for copying files in before the command's own clock starts.
        lifetime_seconds=math.ceil(args.timeout) + 600,
    )
    stop = _StopOnSignals()
    try:
        result = await run_command_in_sandbox(
            args.path,
            args.run,
            limits=limits,
            timeout_seconds=args.timeout,
            log=log,
            on_output=write_output,
        )
    except asyncio.CancelledError:
        if stop.exit_code is None:
            raise
        return stop.exit_code
    except OutputClosedError:
        return EXIT_OUTPUT_CLOSED

    if result.stopped_by == "timeout":
        log(f"Stopped: the command ran longer than {args.timeout:g}s")
        return EXIT_TIMEOUT
    if result.stopped_by == "disk-limit":
        log(f"Stopped: the container used more than {limits.disk_mb} MB of disk")
        return EXIT_DISK_LIMIT
    assert result.exit_code is not None
    log(f"Command exited with code {result.exit_code}")
    return result.exit_code


class _StopOnSignals:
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


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="newcomer",
        description="Copies the git-tracked files of a repo into a fresh Docker container, "
        "runs one command there, and removes the container.",
        allow_abbrev=False,
    )
    parser.add_argument("path", help="root folder of a git repository")
    parser.add_argument("--run", metavar="COMMAND", help="command to run inside the container")
    parser.add_argument(
        "--timeout",
        metavar="SECONDS",
        type=_positive_float,
        default=600.0,
        help="stop the command after this long (default 600)",
    )
    parser.add_argument(
        "--cpus", metavar="N", type=_positive_float, default=DEFAULTS.cpus, help="default %(default)s"
    )
    parser.add_argument(
        "--memory", metavar="MB", type=_positive_int, default=DEFAULTS.memory_mb, help="default %(default)s"
    )
    parser.add_argument(
        "--processes", metavar="N", type=_positive_int, default=DEFAULTS.processes, help="default %(default)s"
    )
    parser.add_argument(
        "--disk",
        metavar="MB",
        type=_positive_int,
        default=DEFAULTS.disk_mb,
        help="checked every few seconds (default %(default)s)",
    )
    return parser.parse_args(argv)


def _positive_float(text: str) -> float:
    try:
        number = float(text)
    except ValueError:
        number = math.nan
    if not (math.isfinite(number) and number > 0):
        raise argparse.ArgumentTypeError(f'must be a positive number, got "{text}"')
    return number


def _positive_int(text: str) -> int:
    if not text.isdecimal() or int(text) == 0:
        raise argparse.ArgumentTypeError(f'must be a positive whole number, got "{text}"')
    return int(text)
