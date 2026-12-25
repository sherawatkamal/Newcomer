"""newcomer investigate"""

import argparse
import asyncio
import json
import shlex
import shutil
from collections.abc import Sequence
from pathlib import Path
from typing import TypeVar

from newcomer.cli_common import (
    EXIT_OUTPUT_CLOSED,
    StopOnSignals,
    add_limits,
    positive_float,
    positive_int,
)
from newcomer.errors import UserError
from newcomer.investigate.report import exit_code, render_terminal, render_trace, to_json
from newcomer.investigate.reproduce import Request, reproduce
from newcomer.investigate.schemas import (
    ExperimentBudget,
    ExperimentPlan,
    Investigation,
    Record,
    RepairPlan,
    ReproductionSpec,
)
from newcomer.investigate.store import DEFAULT_PATH, EventStore, read_investigation
from newcomer.investigate.verify import patches_folder
from newcomer.redact import redact
from newcomer.sandbox.types import SandboxLimits
from newcomer.terminal import OutputClosedError, log, write_output

_File = TypeVar("_File", bound=Record)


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
        raise UserError(_reasons(error)) from None
    plan = _read(args.experiments, ExperimentPlan, "list of experiments") if args.experiments else None
    repairs = _read(args.repairs, RepairPlan, "list of repairs") if args.repairs else None
    budget = ExperimentBudget(
        max_experiments=args.max_experiments,
        command_seconds=args.experiment_timeout,
        total_seconds=args.max_minutes * 60,
    )
    limits = SandboxLimits(cpus=args.cpus, memory_mb=args.memory, processes=args.processes, disk_mb=args.disk)
    stop = StopOnSignals()
    try:
        with EventStore(args.database) as store:
            found = await reproduce(
                args.path,
                request,
                store,
                limits=limits,
                log=lambda line: log(redact(line)),
                plan=plan,
                repairs=repairs,
                budget=budget,
                at_once=args.at_once,
            )
        await write_output(_terminal(found, args.database), "stdout")
    except asyncio.CancelledError:
        if stop.exit_code is None:
            raise
        return stop.exit_code
    except OutputClosedError:
        return EXIT_OUTPUT_CLOSED
    assert found.conclusion
    return exit_code(found)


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


def _read(path: Path, kind: type[_File], what: str) -> _File:
    try:
        return kind.model_validate(json.loads(path.read_text("utf-8")))
    except OSError as error:
        raise UserError(f"Can't read {path}: {error.strerror}") from None
    except ValueError as error:
        raise UserError(f"{path} is not a {what}: {_reasons(error)}") from None


def _reasons(error: ValueError) -> str:
    if not hasattr(error, "errors"):
        return str(error)
    reasons = []
    for part in error.errors():
        place = ".".join(str(step) for step in part["loc"])
        reasons.append(f"{place}: {part['msg']}" if place else str(part["msg"]))
    return "; ".join(reasons[:5]).replace("Value error, ", "")


def _terminal(found: Investigation, database: Path) -> str:
    options = "" if database == DEFAULT_PATH else f" --database {shlex.quote(str(database))}"
    width = shutil.get_terminal_size().columns
    return render_terminal(found, width, options=options, patches=patches_folder(database))


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="newcomer investigate",
        description="Runs a failing command twice, each time in a new container, and says whether it fails "
        "there in the same way. With --experiments, it then tries the changes in that file, each in a "
        "container of its own. With --repairs, it checks the repairs in that file from scratch and saves "
        "each as a patch. No model is used. Finding the cause and the repair by itself is not built yet.",
        epilog="Exit codes: 0 a repair was verified, 1 the failure was reproduced (no repair, or it was "
        "rejected), 2 error, 3 a repair was verified but there were no regression tests, 4 blocked, "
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
        help="must still work after a repair; repeat for more commands (default: the project's tests)",
    )
    parser.add_argument("--folder", default=".", help="where the commands start, inside the repo")
    parser.add_argument(
        "--timeout",
        metavar="SECONDS",
        type=positive_float,
        default=300.0,
        help="time limit for each command (default %(default)g)",
    )
    tests = parser.add_argument_group("experiments")
    tests.add_argument(
        "--experiments", metavar="FILE", type=Path, help="JSON file with hypotheses and experiments"
    )
    parser.add_argument(
        "--repairs", metavar="FILE", type=Path, help="JSON file with repairs to verify, each as exact edits"
    )
    defaults = ExperimentBudget()
    tests.add_argument(
        "--at-once",
        metavar="N",
        type=positive_int,
        default=2,
        help="how many run at the same time, if there is enough memory (default %(default)s)",
    )
    tests.add_argument(
        "--max-experiments",
        metavar="N",
        type=positive_int,
        default=defaults.max_experiments,
        help="default %(default)s",
    )
    tests.add_argument(
        "--experiment-timeout",
        metavar="SECONDS",
        type=positive_float,
        default=defaults.command_seconds,
        help="time limit for each change or observation (default %(default)g); "
        "the failing command keeps --timeout",
    )
    tests.add_argument(
        "--max-minutes",
        metavar="N",
        type=positive_float,
        default=defaults.total_seconds / 60,
        help="time limit for all experiments together (default %(default)g)",
    )
    parser.add_argument("--show", metavar="ID", help="show a saved investigation again")
    parser.add_argument("--json", action="store_true", help="with --show: everything, as JSON")
    parser.add_argument(
        "--database", metavar="FILE", type=Path, default=DEFAULT_PATH,
        help="where investigations are saved (default: ~/.newcomer/investigations.db)",
    )  # fmt: skip
    add_limits(parser)
    return parser
