"""Writes the licenses of everything that built pages contain next to them.

    python -m tools.web_licenses             # the dashboard, after: (cd dashboard && npm ci && npm run build)
    python -m tools.web_licenses website     # the website, after the same there

The build removes the licenses from the code, but they ask to be passed on.
"""

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

NAME = "THIRD_PARTY_LICENSES.txt"
PAGES = {"dashboard": "src/newcomer/web/static", "website": "website/dist"}
BUILT_IN = ("tailwindcss",)
"""Only needed for building, but parts of it are in the pages."""


def collect(source: Path) -> str:
    packages = json.loads((source / "package-lock.json").read_text("utf-8"))["packages"]
    parts = []
    for path, about in sorted(packages.items()):
        name = path.rpartition("node_modules/")[2]
        if not path or (about.get("dev") and name not in BUILT_IN):
            continue
        folder = source / path
        if name.startswith("@types/") or name == "csstype":
            continue  # only types, which never get into the pages
        texts = sorted(
            file for file in folder.glob("*") if file.name.lower().startswith(("licen", "copying", "notice"))
        )
        if not texts:
            raise SystemExit(f"{name} has no license file in {folder}. Is it installed (npm ci)?")
        body = "\n\n".join(file.read_text("utf-8").strip() for file in texts)
        parts.append(f"{name} {about['version']} ({about.get('license', 'see below')})\n\n{body}\n")
    if not parts:
        raise SystemExit("package-lock.json names no packages.")
    line = f"\n{'=' * 80}\n\n"
    return "These pages contain the packages below.\n" + line + line.join(parts)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Writes the licenses of what built pages contain.")
    parser.add_argument("pages", nargs="?", choices=PAGES, default="dashboard")
    source: str = parser.parse_args(argv).pages
    root = Path(__file__).parent.parent
    target = root / PAGES[source] / NAME
    if not (target.parent / "index.html").is_file():
        raise SystemExit(f"Build the pages first: (cd {source} && npm ci && npm run build)")
    target.write_text(collect(root / source), "utf-8")
    print(f"Wrote {target.relative_to(root)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
