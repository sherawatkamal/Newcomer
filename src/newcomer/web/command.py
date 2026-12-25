"""newcomer serve"""

import argparse
from collections.abc import Sequence
from pathlib import Path

from newcomer.errors import UserError
from newcomer.investigate.store import DEFAULT_PATH
from newcomer.models.openai_compatible import is_on_this_computer

DEFAULT_PORT = 8765


def serve(argv: Sequence[str]) -> int:
    args = _parser().parse_args(argv)
    if not is_on_this_computer(args.base_url):
        raise UserError("Only models on this computer are supported so far.")
    try:
        import fastapi  # noqa: F401
        import uvicorn  # noqa: F401
    except ImportError:
        raise UserError(
            "The dashboard needs a few more packages. Install them with: pip install 'newcomer[web]'\n"
            "Or run it once with: uvx --from 'newcomer[web]' newcomer serve"
        ) from None
    from newcomer.web.server import run_server

    return run_server(args.port, args.database, args.base_url, open_browser=not args.no_open)


def _port(text: str) -> int:
    if not text.isdecimal() or int(text) > 65535:
        raise argparse.ArgumentTypeError(f'must be a port, 0 to 65535, got "{text}"')
    return int(text)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="newcomer serve",
        description="Opens a dashboard in your browser, to start, watch and read investigations. It listens "
        "only on this computer (127.0.0.1), and only the printed link gives access. It never applies a "
        "patch. Stop it with Ctrl+C, which also stops a running investigation and removes its containers.",
        allow_abbrev=False,
    )
    parser.add_argument(
        "--port",
        metavar="N",
        type=_port,
        default=DEFAULT_PORT,
        help="0 for any free one (default %(default)s)",
    )
    parser.add_argument(
        "--database", metavar="FILE", type=Path, default=DEFAULT_PATH,
        help="where investigations are saved (default: ~/.newcomer/investigations.db)",
    )  # fmt: skip
    parser.add_argument(
        "--base-url", metavar="URL", default="http://127.0.0.1:11434/v1",
        help="OpenAI-compatible model server (default: Ollama)",
    )  # fmt: skip
    parser.add_argument("--no-open", action="store_true", help="only print the link")
    return parser
