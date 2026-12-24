import re
import shutil
from pathlib import Path

from tests.fixture_answers import Fix, ReadmeCommand
from tests.helpers import git

FIXTURES_DIR = Path(__file__).parent.parent / "fixtures"


def fixture_files() -> list[Path]:
    """The files a user would commit, so not installed packages or caches."""
    listing = git(FIXTURES_DIR, "ls-files", "--cached", "--others", "--exclude-standard", "-z")
    return [FIXTURES_DIR / name for name in sorted(listing.split("\0")) if name]


def fixture_repo(parent: Path, folder: str, fix: Fix | None = None) -> Path:
    """Copies a sample repo to a temp folder and makes it a git root."""
    root = parent / folder
    shutil.copytree(FIXTURES_DIR / folder, root)
    if fix:
        readme = (root / "README.md").read_text()
        assert readme.count(fix.find) == 1, "the fix must match the README exactly once"
        (root / "README.md").write_text(readme.replace(fix.find, fix.replace))
    git(root, "init", "-q")
    git(root, "add", "-A")
    return root


def _blocks(readme: str, language: str) -> list[tuple[str, list[str]]]:
    blocks: list[tuple[str, list[str]]] = []
    section, inside = "", ""
    for line in readme.splitlines():
        if line.startswith("```"):
            inside = "" if inside else line.removeprefix("```") or "plain"
            if inside == language:
                blocks.append((section, []))
        elif inside == language:
            blocks[-1][1].append(line)
        elif not inside and line.startswith("## "):
            section = line.removeprefix("## ")
    return blocks


def readme_commands(readme: str) -> list[ReadmeCommand]:
    """The commands in a README's sh code blocks, in order."""
    return [
        ReadmeCommand(section, line) for section, lines in _blocks(readme, "sh") for line in lines if line
    ]


def readme_sample_output(readme: str) -> str | None:
    """The output a README promises, if it shows any."""
    blocks = _blocks(readme, "text")
    return "\n".join(blocks[0][1]) if blocks else None


def readme_url(readme: str) -> str | None:
    match = re.search(r"http://localhost:\S+", readme)
    return match[0] if match else None
