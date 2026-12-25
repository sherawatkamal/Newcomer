"""What the commands of the command line have in common."""

import argparse
import asyncio
import math
import signal
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from newcomer.errors import UserError
from newcomer.models.ollama import prepare_ollama
from newcomer.models.openai_compatible import OpenAICompatibleProvider, is_on_this_computer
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


def add_model(parser: argparse._ActionsContainer, what_it_does: str) -> None:
    parser.add_argument("--model", default="qwen3.5:9b", help=f"{what_it_does} (default %(default)s)")
    parser.add_argument(
        "--base-url",
        metavar="URL",
        default="http://127.0.0.1:11434/v1",
        help="OpenAI-compatible model server (default: Ollama)",
    )
    parser.add_argument(
        "--context",
        metavar="TOKENS",
        type=positive_int,
        default=32768,
        help="context window (default %(default)s)",
    )
    parser.add_argument(
        "--seed",
        metavar="N",
        type=positive_int,
        default=1,
        help="sent to the model server, which may ignore it (default %(default)s)",
    )
    parser.add_argument(
        "--reply-timeout",
        metavar="SECONDS",
        type=positive_float,
        default=300.0,
        help="time limit for one model reply (default %(default)g)",
    )


@asynccontextmanager
async def open_model(args: argparse.Namespace, model: str) -> AsyncIterator[OpenAICompatibleProvider]:
    """For the options of add_model()."""
    if not is_on_this_computer(args.base_url):
        raise UserError("Only models on this computer are supported so far.")
    provider = OpenAICompatibleProvider(
        args.base_url,
        await prepare_ollama(args.base_url, model, args.context, log),
        context_tokens=args.context,
        reply_timeout_seconds=args.reply_timeout,
        seed=args.seed,
        name=model,
    )
    try:
        yield provider
    finally:
        await provider.close()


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
