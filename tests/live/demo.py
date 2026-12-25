"""Exports saved investigations as demonstrations that can be published. No model and no Docker.

    uv run python -m tests.live.demo FOLDER_OF_THE_STAGE51_DATABASES

Writes docs/demos/NAME/{trace.json,report.txt,fix.patch}. The databases are only read. A trace has the
format of `--show ID --json`, with one more key, `demonstration`, which says what it is and isn't.
"""

import json
import re
import sys
from pathlib import Path

from newcomer.investigate.report import render_terminal, render_trace, to_json
from newcomer.investigate.store import EventStore, read_investigation
from newcomer.investigate.verify import patches_folder

HERE = Path(__file__).parents[2]
DEMOS = HERE / "docs/demos"
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
PRIVATE = re.compile(
    r"/Users/|/home/|/private/|/var/folders/|" + re.escape(Path.home().name) + "|" + EMAIL.pattern,
    re.IGNORECASE,
)


def export(folder: Path, name: str, about: dict[str, str]) -> None:
    database = folder / about["database"]
    patches = patches_folder(database)
    with EventStore(database) as store:
        found = read_investigation(store, about["investigation"])
        trace = json.loads(to_json(store, found, patches))
        report = render_terminal(found, 100, options=" --database FILE", patches=patches)
        report += "\n" + render_trace(store, found)
    label = {key: about[key] for key in ("kind", "project", "commit", "license", "note")}
    outcome = trace["outcome"]
    said = f"{label['kind'].upper()}: {label['note']}\n{label['project']} at {label['commit']}\n\n"
    (fix,) = trace["patches"].values()
    files = {
        "trace.json": json.dumps({"demonstration": label, **trace}, indent=1) + "\n",
        "report.txt": said + report.replace(f"{patches}/", "").rstrip() + "\n",
        "fix.patch": fix,
    }
    (DEMOS / name).mkdir(parents=True, exist_ok=True)
    for file, text in files.items():
        text = EMAIL.sub("[email removed]", text)
        if left := PRIVATE.search(text):
            sys.exit(f"{name}/{file} still has {left[0]!r} in it, so it was not written")
        (DEMOS / name / file).write_text(text)
    print(f"{name}: {outcome['result']}, verified={outcome['verified']}")


if __name__ == "__main__":
    for name, about in json.loads((DEMOS / "demos.json").read_text()).items():
        export(Path(sys.argv[1]).expanduser(), name, about)
