"""What is wrong in each folder of fixtures-investigate, kept outside so that no container gets it.

The engine must never import this file.
"""

import shutil
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from tests.helpers import git

BROKEN_DIR = Path(__file__).parent.parent / "fixtures-investigate"


@dataclass(frozen=True)
class BrokenAnswer:
    folder: str
    language: str
    command: str
    mechanism: str
    kind: str = ""
    test: str = ""
    error_type: str = ""
    message: str = ""
    """The start of the message. Empty for the repo that works."""
    exit_code: int = 1


ANSWERS = [
    BrokenAnswer(
        "guest-list", "python", "python -m pytest",
        "dependency incompatibility: Flask 2.0 with Werkzeug 3",
        "pytest", "tests/test_guests.py", "ImportError",
        "cannot import name 'url_quote' from 'werkzeug.urls'", 2,
    ),
    BrokenAnswer(
        "trail-log", "python", "python trail_log.py hikes.csv",
        "missing dependency: python-dateutil isn't in requirements.txt",
        "python_error", "", "ModuleNotFoundError", "No module named 'dateutil'",
    ),
    BrokenAnswer(
        "form-mailer", "python", "python -m unittest",
        "runtime incompatibility: the cgi module was removed in Python 3.13",
        "unittest", "tests.test_message (unittest.loader._FailedTest.tests.test_message)",
        "ModuleNotFoundError", "No module named 'cgi'",
    ),
    BrokenAnswer(
        "rate-cache", "node", "node src/main.js",
        "configuration: a setting has another name in the config file than in the code",
        "node_error", "", "RangeError", "cacheSeconds must be a positive number, got undefined",
    ),
    BrokenAnswer(
        "split-bill", "node", "npm test",
        "assertion: rounding loses or adds cents",
        "node_test", "test/split.test.js > shares add up to the bill", "AssertionError [ERR_ASSERTION]",
        "Expected values to be strictly equal:\n\n503 !== 500",
    ),
    BrokenAnswer(
        "stock-sheet", "node", "npm run low -- data/stock.csv",
        "dependency incompatibility: csv-parse no longer exports lib/sync",
        "node_error", "", "Error [ERR_PACKAGE_PATH_NOT_EXPORTED]",
        "Package subpath './lib/sync' is not defined",
    ),
    BrokenAnswer("parcel-rates", "python", "python -m pytest", "", exit_code=0),
]  # fmt: skip


REPAIRS: Mapping[str, tuple[tuple[str, str, str], ...]] = {
    "guest-list": (("requirements.txt", "Werkzeug==3.1.3", "Werkzeug==2.3.8"),),
    "trail-log": (
        ("requirements.txt", "tabulate==0.9.0\n", "tabulate==0.9.0\npython-dateutil==2.9.0.post0\n"),
    ),
    "form-mailer": (
        ("formmailer/message.py", "import cgi\n", "from email.message import Message\n"),
        (
            "formmailer/message.py",
            """    _, options = cgi.parse_header(header)
    return options.get("subject", "(none)")
""",
            """    message = Message()
    message["Content-Disposition"] = header
    return message.get_param("subject", "(none)", "Content-Disposition")
""",
        ),
    ),
    "rate-cache": (("config/default.json", '"cacheMinutes": 15', '"cacheSeconds": 900'),),
    "split-bill": (("src/split.js", "Math.round(", "Math.floor("),),
    "stock-sheet": (
        (
            "low.js",
            'const parse = require("csv-parse/lib/sync");',
            'const { parse } = require("csv-parse/sync");',
        ),
    ),
}
"""For each file: the text to replace, and what comes instead."""


def broken_repo(parent: Path, folder: str) -> Path:
    """Copies a repo to a temp folder and makes it a git root."""
    root = parent / folder
    ignore = shutil.ignore_patterns("node_modules", "__pycache__", ".pytest_cache")
    shutil.copytree(BROKEN_DIR / folder, root, ignore=ignore)
    git(root, "init", "-q")
    git(root, "add", "-A")
    return root
