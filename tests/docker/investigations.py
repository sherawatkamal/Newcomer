"""Helpers for the Docker tests of `newcomer investigate`."""

from pathlib import Path

from newcomer.investigate.schemas import Event, Investigation, Run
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
        return [str(event.data["container"]) for event in self.events() if event.type == "run_started"]

    def output(self, run: Run, execution: str) -> str:
        with EventStore(self.database) as store:
            text = store.output(self.id, f"run{run.number}-{execution}")
        assert text is not None
        return text


def outcome(found: Investigation) -> str:
    assert found.conclusion
    return found.conclusion.outcome
