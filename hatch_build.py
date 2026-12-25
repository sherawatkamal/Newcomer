"""Refuses to build a package without the dashboard's pages. Git ignores them, so they are easy to forget."""

import re
from pathlib import Path
from typing import Any

from hatchling.builders.hooks.plugin.interface import BuildHookInterface

HOW = "Build the pages first: (cd dashboard && npm ci && npm run build)"


def find_problem(static: Path) -> str:
    """Empty if the page and every file that it needs are there."""
    index = static / "index.html"
    if not index.is_file():
        return "The dashboard's pages were not built."
    needed = re.findall(r'(?:src|href)="/([^"]+)"', index.read_text("utf-8"))
    if not {".js", ".css"} <= {Path(name).suffix for name in needed}:
        return "The dashboard's page names no script or no styles."
    for sheet in [name for name in needed if name.endswith(".css") and (static / name).is_file()]:
        needed += re.findall(r"url\([\"']?/([^)\"']+)", (static / sheet).read_text("utf-8"))
    for name in needed:
        if not (static / name).is_file() or not (static / name).stat().st_size:
            return f"The dashboard's page needs {name}, which is missing or empty."
    return ""


class PagesHook(BuildHookInterface):  # type: ignore[type-arg]
    def initialize(self, version: str, build_data: dict[str, Any]) -> None:
        if version == "editable":  # for development, where the server itself says that they are missing
            return
        if problem := find_problem(Path(self.root) / "src/newcomer/web/static"):
            raise RuntimeError(f"{problem} {HOW}")
