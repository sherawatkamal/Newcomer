"""newcomer investigate"""

import argparse
import asyncio
import shlex
import shutil
from collections.abc import Sequence
from pathlib import Path

from newcomer.cli_common import (
    EXIT_OUTPUT_CLOSED,
    StopOnSignals,
    add_limits,
    positive_float,
)
from newcomer.errors import UserError
from newcomer.investigate.report import EXIT_CODES, render_terminal, render_trace, to_json
from newcomer.investigate.reproduce import Request, reproduce
from newcomer.investigate.schemas import Investigation, ReproductionSpec
from newcomer.investigate.store import DEFAULT_PATH, EventStore, read_investigation
from newcomer.redact import redact
from newcomer.sandbox.types import SandboxLimits
from newcomer.terminal import OutputClosedError, log, write_output


def investigate(argv: Sequence[str]) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    if args.show:
        if args.path or args.command:
            parser.error("--show takes no path and no --command")
        return asyncio.run(_show(args))
    if not args.path or not args.command:
        parser.error("a path and --command are needed, or --show ID")
    if args.json:
        parser.error("--json only works with --show")
    return asyncio.run(_investigate(args))


async def _investigate(args: argparse.Namespace) -> int:
    request = Request(
        command=args.command,
        setup=() if args.no_setup else tuple(args.setup) if args.setup else None,
        expected_error=args.expect,
        regression=tuple(args.check) if args.check else None,
        folder=str(Path(args.folder)),
        timeout_seconds=args.timeout,
    )
    try:
        # Checked before anything starts.
        ReproductionSpec(
            setup=request.setup or (),
            command=request.command,
            regression=request.regression or (),
            folder=request.folder,
            timeout_seconds=request.timeout_seconds,
        )
    except ValueError as error:
        reasons = [str(e["msg"]) for e in error.errors()] if hasattr(error, "errors") else [str(error)]
        raise UserError("; ".join(reasons).replace("Value error, ", "")) from None
    limits = SandboxLimits(cpus=args.cpus, memory_mb=args.memory, processes=args.processes, disk_mb=args.disk)
    stop = StopOnSignals()
    try:
        with EventStore(args.database) as store:
            found = await reproduce(
                args.path, request, store, limits=limits, log=lambda line: log(redact(line))
            )
        await write_output(_terminal(found, args.database), "stdout")
    except asyncio.CancelledError:
        if stop.exit_code is None:
            raise
        return stop.exit_code
    except OutputClosedError:
        return EXIT_OUTPUT_CLOSED
    assert found.conclusion
    return EXIT_CODES[found.conclusion.outcome]


async def _show(args: argparse.Namespace) -> int:
    if not args.database.exists():
        raise UserError(f"There are no saved investigations in {args.database}.")
    with EventStore(args.database) as store:
        found = read_investigation(store, args.show)
        if args.json:
            text = to_json(store, found) + "\n"
        else:
            text = _terminal(found, args.database) + "\n" + render_trace(store, found)
    try:
        await write_output(text, "stdout")
    except OutputClosedError:
        return EXIT_OUTPUT_CLOSED
    return 0


def _terminal(found: Investigation, database: Path) -> str:
    options = "" if database == DEFAULT_PATH else f" --database {shlex.quote(str(database))}"
    return render_terminal(found, shutil.get_terminal_size().columns, options=options)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="newcomer investigate",
        description="Runs a failing command twice, each time in a new container, and says whether it fails "
        "there in the same way. No model is used. Finding the cause and repairing it are not built yet.",
        epilog="Exit codes: 1 the failure was reproduced, 2 error, 4 blocked, "
        "5 not reproduced or no clear answer, 130 stopped with Ctrl+C.",
        allow_abbrev=False,
    )
    parser.add_argument("path", nargs="?", help="root folder of a git repository")
    parser.add_argument("--command", metavar="COMMAND", help="the command that fails")
    parser.add_argument("--expect", metavar="TEXT", default="", help="part of the error message you see")
    setup = parser.add_mutually_exclusive_group()
    setup.add_argument(
        "--setup",
        metavar="COMMAND",
        action="append",
        help="what to run first; repeat for more commands (default: found in the project's files)",
    )
    setup.add_argument("--no-setup", action="store_true", help="run nothing first")
    parser.add_argument(
        "--check",
        metavar="COMMAND",
        action="append",
        help="must still work after a repair; saved for later, not run yet (default: the project's tests)",
    )
    parser.add_argument("--folder", default=".", help="where the commands start, inside the repo")
    parser.add_argument(
        "--timeout",
        metavar="SECONDS",
        type=positive_float,
        default=300.0,
        help="time limit for each command (default %(default)g)",
    )
    parser.add_argument("--show", metavar="ID", help="show a saved investigation again")
    parser.add_argument("--json", action="store_true", help="with --show: everything, as JSON")
    parser.add_argument(
        "--database", metavar="FILE", type=Path, default=DEFAULT_PATH,
        help="where investigations are saved (default: ~/.newcomer/investigations.db)",
    )  # fmt: skip
    add_limits(parser)
    return parser
