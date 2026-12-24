"""Saves what happened in a run. The readable report comes in a later step."""

import json
import re
import secrets
import time
from dataclasses import asdict
from pathlib import Path

from newcomer.agent.run import TestReport

REPORTS_DIR = Path.home() / ".newcomer" / "reports"


def save_log(report: TestReport, folder: Path = REPORTS_DIR) -> Path:
    """Only the user can read it: a project's output may be private."""
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    name = re.sub(r"[^\w.-]+", "-", report.repo) or "repo"
    path = folder / f"{name}-{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(2)}.json"
    path.touch(mode=0o600, exist_ok=False)
    path.write_text(json.dumps(asdict(report), indent=2), encoding="utf-8")
    return path
