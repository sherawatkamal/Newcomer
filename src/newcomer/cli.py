import argparse
import asyncio
import math
import shutil
import signal
import sys
import traceback
from collections.abc import Callable, Sequence
from pathlib import Path

from newcomer.agent.newcomer import AgentLimits
from newcomer.agent.run import TestReport, test_readme
from newcomer.errors import UserError
from newcomer.models.ollama import prepare_ollama
from newcomer.models.openai_compatible import OpenAICompatibleProvider, is_on_this_computer
from newcomer.redact import redact
from newcomer.report import (
    EXIT_CODES,
    REPORTS_DIR,
    prepare_folder,
    rebuild,
    render_terminal,
    save_report,
)
from newcomer.sandbox.run_command import run_command_in_sandbox
from newcomer.sandbox.types import SandboxLimits
from newcomer.terminal import OutputClosedError, log, write_output

EXIT_ERROR = 2
EXIT_TIMEOUT = 124
EXIT_DISK_LIMIT = 125
EXIT_OUTPUT_CLOSED = 128 + signal.SIGPIPE

OUT_HELP = "where to save reports (default: ~/.newcomer/reports)"

DEFAULTS = SandboxLimits()
AGENT_DEFAULTS = AgentLimits()
DEFAULT_RUN_TIMEOUT = 600.0
DEFAULT_STEP_TIMEOUT = AGENT_DEFAULTS.command_seconds


def main(argv: Sequence[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    try:
        if argv and argv[0] in _SUBCOMMANDS:
            return _SUBCOMMANDS[argv[0]](argv[1:])
        return asyncio.run(_run(_parse_args(argv)))
    except UserError as error:
        log(str(error))
    except Exception:
        log(traceback.format_exc().rstrip())
    return EXIT_ERROR


async def _run(args: argparse.Namespace) -> int:
    timeout = args.timeout or (DEFAULT_RUN_TIMEOUT if args.run else DEFAULT_STEP_TIMEOUT)
    limits = SandboxLimits(
        cpus=args.cpus,
        memory_mb=args.memory,
        processes=args.processes,
        disk_mb=args.disk,
        # Room for copying files in before the command's own clock starts.
        lifetime_seconds=math.ceil(timeout) + 600,
    )
    stop = _StopOnSignals()
    try:
        if args.run is None:
            return await _test_readme(args, limits, timeout)
        result = await run_command_in_sandbox(
            args.path,
            args.run,
            limits=limits,
            timeout_seconds=timeout,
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
        log(f"Stopped: the command ran longer than {timeout:g}s")
        return EXIT_TIMEOUT
    if result.stopped_by == "disk-limit":
        log(f"Stopped: the container used more than {limits.disk_mb} MB of disk")
        return EXIT_DISK_LIMIT
    assert result.exit_code is not None
    log(f"Command exited with code {result.exit_code}")
    return result.exit_code


async def _test_readme(args: argparse.Namespace, limits: SandboxLimits, command_seconds: float) -> int:
    if not is_on_this_computer(args.base_url):
        raise UserError("Only models on this computer are supported so far.")
    prepare_folder(args.out)

    providers: dict[str, OpenAICompatibleProvider] = {}
    try:
        for model in dict.fromkeys((args.model, args.reviewer_model or args.model)):
            name = await prepare_ollama(args.base_url, model, args.context, log)
            providers[model] = OpenAICompatibleProvider(
                args.base_url,
                name,
                context_tokens=args.context,
                reply_timeout_seconds=args.reply_timeout,
                seed=args.seed,
                name=model,
            )
        report = await test_readme(
            args.path,
            providers[args.model],
            providers[args.reviewer_model or args.model],
            sandbox_limits=limits,
            agent_limits=AgentLimits(args.max_steps, args.max_minutes * 60, command_seconds),
            log=lambda line: log(redact(line)),
        )
    finally:
        for provider in providers.values():
            await provider.close()
    markdown, shown = save_report(report, args.out)
    await _show(shown, markdown)
    return EXIT_CODES[report.verdict.result]


def _rebuild_report(argv: Sequence[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="newcomer report",
        description="Rebuilds the report of an earlier run from its saved log, without running anything. "
        "Exits with 0 if that worked, whatever the result of the run was.",
        allow_abbrev=False,
    )
    parser.add_argument("log", type=Path, help="a .json file from an earlier run")
    parser.add_argument("--out", metavar="FOLDER", type=Path, default=REPORTS_DIR, help=OUT_HELP)
    args = parser.parse_args(argv)
    markdown, report = rebuild(args.log, args.out)
    try:
        asyncio.run(_show(report, markdown))
    except OutputClosedError:
        return EXIT_OUTPUT_CLOSED
    return 0


def _investigate(argv: Sequence[str]) -> int:
    raise UserError(
        "newcomer investigate isn't available yet.\n"
        "To test a folder that is itself called investigate: newcomer ./investigate"
    )


_SUBCOMMANDS: dict[str, Callable[[Sequence[str]], int]] = {
    "report": _rebuild_report,
    "investigate": _investigate,
}
"""Anything else is the path of a repo to test, as in "newcomer path/to/repo"."""


async def _show(report: TestReport, markdown: Path) -> None:
    width = shutil.get_terminal_size().columns
    await write_output(render_terminal(report, str(markdown), width), "stdout")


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
        description="Tests whether a new user can get a project running using only its README, "
        "in a fresh Docker container.",
        epilog="Exit codes: 0 passed, 1 stuck, 2 error, 3 passed with README gaps, 4 blocked, "
        "5 inconclusive. With --run: the command's own code. "
        "To rebuild a report from a saved log: newcomer report LOG. "
        "To test a folder that is itself called report or investigate: newcomer ./report",
        allow_abbrev=False,
    )
    parser.add_argument("path", help="root folder of a git repository")
    parser.add_argument(
        "--run", metavar="COMMAND", help="only run this command in the container; no model is used"
    )
    parser.add_argument("--out", metavar="FOLDER", type=Path, default=REPORTS_DIR, help=OUT_HELP)
    parser.add_argument("--model", default="qwen3.5:9b", help="follows the README (default %(default)s)")
    parser.add_argument(
        "--reviewer-model", metavar="MODEL", help="reviews the log (default: same as --model)"
    )
    parser.add_argument(
        "--base-url",
        metavar="URL",
        default="http://127.0.0.1:11434/v1",
        help="OpenAI-compatible model server (default: Ollama)",
    )
    parser.add_argument(
        "--context",
        metavar="TOKENS",
        type=_positive_int,
        default=32768,
        help="context window (default %(default)s)",
    )
    parser.add_argument(
        "--seed",
        metavar="N",
        type=_positive_int,
        default=1,
        help="sent to the model server, which may ignore it (default %(default)s)",
    )
    parser.add_argument(
        "--max-steps",
        metavar="N",
        type=_positive_int,
        default=AGENT_DEFAULTS.max_steps,
        help="default %(default)s",
    )
    parser.add_argument(
        "--max-minutes",
        metavar="N",
        type=_positive_float,
        default=AGENT_DEFAULTS.max_seconds / 60,
        help="time limit for the agent (default %(default)g)",
    )
    parser.add_argument(
        "--reply-timeout",
        metavar="SECONDS",
        type=_positive_float,
        default=300.0,
        help="time limit for one model reply (default %(default)g)",
    )
    parser.add_argument(
        "--timeout",
        metavar="SECONDS",
        type=_positive_float,
        default=None,
        help="time limit for one command (default 300, or 600 with --run)",
    )
    parser.add_argument(
        "--cpus", metavar="N", type=_positive_float, default=DEFAULTS.cpus, help="default %(default)s"
    )
    parser.add_argument(
        "--memory",
        metavar="MB",
        type=_positive_int,
        default=None,
        help="default: 65%% of what Docker has, up to 4096",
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
