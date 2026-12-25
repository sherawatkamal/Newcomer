"""Saves every event of an investigation at once, so that nothing is lost if it stops halfway."""

import json
import os
import secrets
import sqlite3
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from newcomer.errors import UserError
from newcomer.investigate.schemas import (
    Comparison,
    Conclusion,
    Environment,
    Event,
    Execution,
    ExperimentResult,
    Hypothesis,
    Investigation,
    RepoProfile,
    ReproductionSpec,
    Run,
)
from newcomer.redact import safe

DEFAULT_PATH = Path.home() / ".newcomer" / "investigations.db"
SCHEMA_VERSION = 1
WAIT_SECONDS = 10

_TABLES = """
CREATE TABLE events (
  investigation_id TEXT NOT NULL,
  seq INTEGER NOT NULL,
  at TEXT NOT NULL,
  type TEXT NOT NULL,
  data TEXT NOT NULL,
  PRIMARY KEY (investigation_id, seq)
);
CREATE TABLE outputs (
  investigation_id TEXT NOT NULL,
  execution_id TEXT NOT NULL,
  text TEXT NOT NULL,
  PRIMARY KEY (investigation_id, execution_id)
);
"""


_OLD_VERDICT = "verified_without_regression_tests"
_RENAMED = ("verification_finished", "repair_retried", "hypothesis_status_updated")


def _with_todays_names(kind: str, data: dict[str, Any], unverified: set[str]) -> dict[str, Any]:
    """Older investigations used names with "verified" in them for what is only target_resolved. Nothing
    may read them as verified, so they are translated here. What is saved stays as it is."""
    if kind == "verification_finished" and data["result"]["verdict"] == _OLD_VERDICT:
        return {**data, "result": {**data["result"], "verdict": "target_resolved"}}
    if kind == "repair_retried" and data.get("verdict") == _OLD_VERDICT:
        return {**data, "verdict": "target_resolved"}
    renamed = kind == "hypothesis_status_updated" and data["status"] == "repair_verified"
    if renamed and data.get("because_of") in unverified:
        return {**data, "status": "target_resolved"}
    return data


def _create_private(path: Path) -> None:
    """An empty file that nobody else can read, not even for a moment.

    It is closed before it gets its name. Closing any descriptor of a file drops all locks that this process
    has on it, so closing the database itself could let two writers in at once.
    """
    descriptor, name = tempfile.mkstemp(dir=path.parent, prefix=f"{path.name}-")
    os.close(descriptor)
    try:
        os.link(name, path)
    except FileExistsError:
        pass  # Someone else was faster.
    except OSError:
        # Some drives have no links, such as exFAT. An existing file is still never opened.
        with suppress(FileExistsError):
            os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600))
    finally:
        os.unlink(name)


class EventStore:
    """One SQLite file. Everything that goes in is redacted here, so no caller can forget it."""

    def __init__(self, path: Path = DEFAULT_PATH) -> None:
        self.path = path
        try:
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            if not path.exists():
                _create_private(path)
            self._db = sqlite3.connect(path, timeout=WAIT_SECONDS, isolation_level=None)
        except (OSError, sqlite3.Error) as error:
            raise UserError(f"Can't open {path}: {error}") from None
        try:
            with self._transaction():
                (version,) = self._db.execute("PRAGMA user_version").fetchone()
                if version == 0:
                    for statement in _TABLES.split(";"):
                        self._db.execute(statement)
                    self._db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        except sqlite3.Error as error:
            self._db.close()
            raise UserError(f"Can't use {path} as a database: {error}") from None
        if version > SCHEMA_VERSION:
            self._db.close()
            raise UserError(f"{path} was made by a newer version of Newcomer. Upgrade Newcomer to use it.")

    @contextmanager
    def _transaction(self) -> Iterator[None]:
        # IMMEDIATE takes the write lock now, so nobody can use the same number in between.
        self._db.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self._db.execute("ROLLBACK")
            raise
        self._db.execute("COMMIT")

    def append(self, investigation_id: str, kind: str, data: dict[str, Any]) -> int:
        """Saves an event and returns its number: 1, 2, 3, ... for each investigation."""
        text = json.dumps(safe(data))
        with self._transaction():
            (seq,) = self._db.execute(
                "SELECT COALESCE(MAX(seq), 0) + 1 FROM events WHERE investigation_id = ?", (investigation_id,)
            ).fetchone()
            self._db.execute(
                "INSERT INTO events VALUES (?, ?, ?, ?, ?)",
                (investigation_id, seq, datetime.now(UTC).isoformat(), kind, text),
            )
        return int(seq)

    def save_output(self, investigation_id: str, execution_id: str, text: str) -> str:
        """Returns the text as it was saved. Fingerprints use that, so that line numbers fit."""
        saved = str(safe(text)).replace("\r\n", "\n")
        with self._transaction():
            self._db.execute("INSERT INTO outputs VALUES (?, ?, ?)", (investigation_id, execution_id, saved))
        return saved

    def output(self, investigation_id: str, execution_id: str) -> str | None:
        row = self._db.execute(
            "SELECT text FROM outputs WHERE investigation_id = ? AND execution_id = ?",
            (investigation_id, execution_id),
        ).fetchone()
        return None if row is None else str(row[0])

    def events(self, investigation_id: str, after: int = 0) -> list[Event]:
        rows = self._db.execute(
            "SELECT seq, at, type, data FROM events WHERE investigation_id = ? AND seq > ? ORDER BY seq",
            (investigation_id, after),
        )
        found = [(seq, at, kind, json.loads(data)) for seq, at, kind, data in rows]
        unverified = self._unverified(investigation_id) if any(e[2] in _RENAMED for e in found) else set()
        return [
            Event(
                investigation_id=investigation_id,
                seq=seq,
                at=at,
                type=kind,
                data=_with_todays_names(kind, data, unverified),
            )
            for seq, at, kind, data in found
        ]

    def ids(self) -> list[str]:
        """All investigations, the newest first."""
        rows = self._db.execute(
            "SELECT investigation_id FROM events WHERE seq = 1 ORDER BY at DESC, investigation_id DESC"
        )
        return [str(name) for (name,) in rows]

    def _unverified(self, investigation_id: str) -> set[str]:
        """The accepted repairs that nothing showed to be free of side effects."""
        rows = self._db.execute(
            "SELECT data FROM events WHERE investigation_id = ? AND type = 'verification_finished'",
            (investigation_id,),
        )
        results = [json.loads(data)["result"] for (data,) in rows]
        return {r["candidate_id"] for r in results if r["verdict"] in (_OLD_VERDICT, "target_resolved")}

    def close(self) -> None:
        self._db.close()

    def __enter__(self) -> "EventStore":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


def new_id() -> str:
    return f"inv-{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(3)}"


def output_names(store: EventStore, investigation_id: str) -> list[str]:
    """The ids of all saved outputs, in the order in which their commands ended."""
    finished = [e.data["execution"] for e in store.events(investigation_id) if e.type == "command_finished"]
    return [str(execution["id"]) for execution in finished if isinstance(execution, dict)]


def find_output(store: EventStore, investigation_id: str, asked: str) -> str:
    """The id of the output that is meant. An experiment that shares the run of another has no output
    of its own, so its id stands for that of the run. An id without a command means the last one, which
    is the one that decided. Returns what was asked for if nothing fits."""
    names = output_names(store, investigation_id)
    if asked in names:
        return asked
    owner, _, command = asked.partition("-")
    for event in store.events(investigation_id):
        if event.type == "experiment_completed":
            result = event.data["result"]
            if isinstance(result, dict) and result["experiment_id"] == owner and result["duplicate_of"]:
                owner = str(result["duplicate_of"])
    if f"{owner}-{command}" in names:
        return f"{owner}-{command}"
    of_owner = [name for name in names if name.startswith(f"{owner}-")]
    return of_owner[-1] if of_owner else asked


def read_investigation(store: EventStore, investigation_id: str) -> Investigation:
    """Replays the events. Works the same for one that finished and one that was killed."""
    events = store.events(investigation_id)
    if not events or events[0].type != "investigation_started":
        raise UserError(f"There is no investigation {investigation_id}.")
    fields: dict[str, Any] = {"id": investigation_id, "created_at": events[0].at}
    runs: dict[int, dict[str, Any]] = {}
    hypotheses: dict[str, dict[str, Any]] = {}
    experiments: dict[str, dict[str, Any]] = {}
    repairs: dict[str, dict[str, Any]] = {}
    for event in events:
        data: dict[str, Any] = dict(event.data)
        run = runs.setdefault(data["run"], {"number": data["run"]}) if "run" in data else {}
        # The preparation and the control run have the same events, but aren't experiments.
        if isinstance(name := data.get("experiment"), str):
            run = experiments.get(name, {})
        # So has the regression baseline, which isn't a repair.
        if isinstance(name := data.get("repair"), str):
            run = repairs.get(name, {})
        match event.type:
            case "investigation_started":
                fields |= {name: data[name] for name in ("repo", "snapshot_sha256", "notes")}
            case "profile_recorded":
                fields["profile"] = RepoProfile.model_validate(data["profile"])
            case "contract_frozen":
                fields["contract"] = ReproductionSpec.model_validate(data["contract"])
                fields |= {"contract_sha256": data["sha256"], "given": data["given"]}
            case "run_started" | "experiment_started" | "verification_started":
                run["container"] = data["container"]
            case "command_finished":
                run.setdefault("executions", []).append(Execution.model_validate(data["execution"]))
            case "environment_recorded":
                run["environment"] = Environment.model_validate(data["environment"])
            case "failure_fingerprinted":
                run |= {"fingerprint": data["fingerprint"], "expected": data["expected"]}
            case "run_finished":
                run |= {"status": data["status"], "detail": data["detail"]}
            case "environment_prepared":
                fields["prepared_image_id"] = data["image_id"]
            case "control_finished":
                fields["control"] = data["fingerprint"]
            case "experiments_stopped":
                fields["experiments_note"] = data["reason"]
            case "hypothesis_proposed":
                hypothesis = Hypothesis.model_validate(data["hypothesis"])
                hypotheses[hypothesis.id] = {"hypothesis": hypothesis}
            case "hypothesis_status_updated":
                hypotheses[data["hypothesis"]] |= {"status": data["status"], "reason": data["reason"]}
            case "hypothesis_abandoned":
                hypotheses[data["hypothesis"]]["abandoned"] = data["reason"]
            case "diagnosis_recorded":
                fields |= {"diagnosis": data["diagnosis"], "agent": data["usage"]}
            case "experiment_scheduled":
                experiments[data["experiment"]["id"]] = {"experiment": data["experiment"]}
            case "intervention_applied":
                run.setdefault("applied", []).append(data["detail"])
            case "experiment_completed" | "experiment_cancelled":
                run["result"] = ExperimentResult.model_validate(data["result"])
            case "repair_received":
                repairs[data["candidate"]["id"]] = {"candidate": data["candidate"]}
            case "patch_created":
                run["patch"] = data["patch"]
            case "baseline_recorded":
                fields["baseline"] = data["baseline"]
            case "verification_finished":
                run["result"] = data["result"]
            case "repair_ended":
                fields |= {"repair_outcome": data["repair_outcome"], "repairer": data["usage"]}
            case "repairs_stopped":
                fields["repairs_note"] = data["reason"]
            case "runs_compared":
                fields["comparison"] = Comparison.model_validate(data["comparison"])
            case "finished":
                fields["conclusion"] = Conclusion.model_validate(data["conclusion"])
    for run in runs.values():
        run.setdefault("status", "unfinished")
    fields["runs"] = [Run.model_validate(runs[number]) for number in sorted(runs)]
    fields |= {"hypotheses": list(hypotheses.values()), "experiments": list(experiments.values())}
    fields["repairs"] = list(repairs.values())
    return Investigation.model_validate(fields)
