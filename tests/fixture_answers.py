"""What should happen when each sample repo's README is followed.

This lives outside fixtures/ so it can never be copied into a container.
"""

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class ReadmeCommand:
    section: str
    command: str


@dataclass(frozen=True)
class Fix:
    """The smallest README change that solves the problem."""

    find: str
    """Occurs exactly once in the README."""
    replace: str


@dataclass(frozen=True)
class Problem:
    summary: str
    expected_result: Literal["stuck"]
    stuck_at: ReadmeCommand
    error: str
    """Pattern for the error a newcomer sees."""
    fix: Fix
    prerequisite: str = "true"
    """Installs a prerequisite that the corrected README names."""


@dataclass(frozen=True)
class FixtureAnswer:
    folder: str
    language: Literal["Node", "Python"]
    type: Literal["command-line", "web app"]
    works_when: str
    """Pattern seen in the page or command output once the project really works."""
    oldest_runtime: str
    """The oldest version that the (corrected) README promises will work."""
    problem: Problem | None = None


FIXTURES = [
    FixtureAnswer(
        folder="margin-notes",
        language="Node",
        type="web app",
        works_when=r"<h1>Notes</h1>.*garden.*reading",
        oldest_runtime="node@22.0.0",
    ),
    FixtureAnswer(
        folder="tallycsv",
        language="Node",
        type="command-line",
        works_when=r"^travel\s+412\.50\nfood\s+96\.20\noffice\s+38\.75$",
        oldest_runtime="node@22.0.0",
        problem=Problem(
            summary="missing install step",
            expected_result="stuck",
            stuck_at=ReadmeCommand("Usage", "node bin/tallycsv.js data/expenses.csv category amount"),
            error=r"Cannot find package 'csv-parse'",
            fix=Fix("## Usage\n", "## Install\n\n```sh\nnpm install\n```\n\n## Usage\n"),
        ),
    ),
    FixtureAnswer(
        folder="lunch-board",
        language="Python",
        type="web app",
        works_when=r"Tomato soup: 4\.50 EUR",
        oldest_runtime="python@3.10",
        problem=Problem(
            summary="undocumented environment variable",
            expected_result="stuck",
            stuck_at=ReadmeCommand("Getting started", "python app.py"),
            error=r"KeyError: 'MENU_CURRENCY'",
            fix=Fix(
                "Start the app:\n\n```sh\n",
                "Set the currency shown next to each price, then start the app:\n\n"
                "```sh\nexport MENU_CURRENCY=EUR\n",
            ),
        ),
    ),
    FixtureAnswer(
        folder="pixkind",
        language="Python",
        type="command-line",
        works_when=r"^samples/dot\.gif: gif\nsamples/pixel\.jpg: png$",
        oldest_runtime="python@3.12",
        problem=Problem(
            summary="wrong runtime version",
            expected_result="stuck",
            stuck_at=ReadmeCommand("Install", "pip install ."),
            error=r"requires a different Python: 3\.14\.\d+ not in '<3\.13,>=3\.10'",
            fix=Fix("- Python 3.14\n", "- Python 3.12\n"),
            prerequisite=(
                'mise install --quiet python@3.12 && export PATH="$(mise where python@3.12)/bin:$PATH"'
            ),
        ),
    ),
    FixtureAnswer(
        folder="tripcalc",
        language="Node",
        type="web app",
        works_when=r'"cost":28\.08',
        oldest_runtime="node@22.0.0",
        problem=Problem(
            summary="wrong start command",
            expected_result="stuck",
            stuck_at=ReadmeCommand("Getting started", "npm run serve"),
            error=r'Missing script: "serve"',
            fix=Fix("npm run serve", "npm start"),
        ),
    ),
]
