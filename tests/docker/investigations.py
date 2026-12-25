"""Helpers for the Docker tests of `newcomer investigate`."""

import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from newcomer.investigate.schemas import (
    Event,
    ExperimentResult,
    Investigation,
    Run,
    VerificationResult,
)
from newcomer.investigate.store import EventStore, read_investigation
from tests.helpers import Cli, container_exists


class Case:
    """One investigation through the real command, with a database of its own."""

    def __init__(self, repo: Path, *args: str) -> None:
        self.database = repo.parent / f"{repo.name}.db"
        self.cli = Cli("investigate", repo, "--database", self.database, *args)

    def finish(self) -> Investigation:
        """Also checks what must hold for every investigation, however it ends."""
        result = self.cli.finish(300)
        self.code, self.stdout, self.stderr = result.code, result.stdout, result.stderr
        events = self.events()
        assert [event.seq for event in events] == list(range(1, len(events) + 1))
        assert events[-1].type == "finished"
        for name in self.containers():
            assert not container_exists(name)
        return self.read()

    def read(self) -> Investigation:
        with EventStore(self.database) as store:
            return read_investigation(store, self.id)

    def events(self) -> list[Event]:
        with EventStore(self.database) as store:
            return store.events(self.id)

    @property
    def id(self) -> str:
        return self.cli.until(r"Investigation (inv-[\w-]+)")[1]

    def show(self) -> str:
        result = Cli("investigate", "--show", self.id, "--database", self.database).finish()
        assert result.code == 0, result.stderr
        return result.stdout

    def containers(self) -> list[str]:
        """All of them: for runs, for preparing, for the control run and for experiments."""
        return [str(event.data["container"]) for event in self.events() if "container" in event.data]

    def image(self) -> str:
        """The name of the prepared image."""
        return next(str(e.data["image"]) for e in self.events() if e.type == "environment_prepared")

    def output(self, run: Run, execution: str) -> str:
        return self.output_of(f"run{run.number}-{execution}")

    def output_of(self, execution: str) -> str:
        with EventStore(self.database) as store:
            text = store.output(self.id, execution)
        assert text is not None
        return text


Change = Mapping[str, str]


def variable(name: str, value: str) -> Change:
    return {"kind": "variable", "name": name, "value": value}


def package(language: str, name: str, version: str) -> Change:
    return {"kind": "package", "language": language, "name": name, "version": version}


def runtime(language: str, version: str) -> Change:
    return {"kind": "runtime", "language": language, "version": version}


def edit(path: str, old: str, new: str) -> Change:
    return {"kind": "edit", "path": path, "old": old, "new": new}


def change(*changes: Change, expect: str = "passes", of: str = "H1") -> dict[str, Any]:
    return {
        "hypothesis_id": of,
        "action": {"kind": "intervene", "changes": changes},
        "expectation": {"kind": "target", "result": expect},
    }


def look(command: str, of: str = "H1", **expectation: Any) -> dict[str, Any]:
    return {
        "hypothesis_id": of,
        "action": {"kind": "observe", "command": command},
        "expectation": {"kind": "output", **expectation},
    }


def with_experiments(repo: Path, command: str, experiments: Sequence[Any], *args: str) -> Case:
    """Two hypotheses, H1 and H2, and these experiments."""
    plan = repo.parent / f"{repo.name}-plan.json"
    hypotheses = [{"id": n, "statement": f"{n} is the cause", "category": "other"} for n in ("H1", "H2")]
    plan.write_text(json.dumps({"hypotheses": hypotheses, "experiments": experiments}))
    return Case(repo, "--command", command, "--experiments", str(plan), *args)


def with_repairs(repo: Path, command: str, repairs: Sequence[Sequence[Change]], *args: str) -> Case:
    """Each repair is a list of edits."""
    plan = repo.parent / f"{repo.name}-repairs.json"
    plan.write_text(
        json.dumps({"repairs": [{"explanation": "try this", "edits": edits} for edits in repairs]})
    )
    return Case(repo, "--command", command, "--repairs", str(plan), *args)


def verdicts(found: Investigation) -> list[VerificationResult]:
    assert found.repairs_note == ""
    done = [state.result for state in found.repairs]
    assert all(done)
    return [result for result in done if result]


def results(found: Investigation) -> list[ExperimentResult]:
    assert found.experiments_note == ""
    done = [state.result for state in found.experiments]
    assert all(done)
    return [result for result in done if result]


def outcomes(found: Investigation) -> list[str]:
    return [result.outcome for result in results(found)]


def statuses(found: Investigation) -> list[str]:
    return [state.status for state in found.hypotheses]


def outcome(found: Investigation) -> str:
    assert found.conclusion
    return found.conclusion.outcome
