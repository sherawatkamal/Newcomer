"""The Diagnostic Agent in real containers, with a fake model. The unit tests cover the rest."""

import asyncio
from pathlib import Path

import pytest

from newcomer.investigate.report import exit_code
from newcomer.investigate.reproduce import Request, reproduce
from newcomer.investigate.schemas import ExperimentBudget, Investigation
from newcomer.investigate.store import EventStore, read_investigation
from newcomer.models.types import Turn
from newcomer.sandbox.types import SandboxLimits
from tests.fakes import FakeProvider, Message, call
from tests.helpers import container_exists, docker, make_repo

FILES = {
    "table.js": "const rows = require('./rows.json');\nconsole.log(rows.items.map((r) => r.name).join());\n",
    "rows.json": '{ "entries": [{ "name": "ink" }] }\n',
}
HYPOTHESES = [
    {"id": "H1", "statement": "rows.json has a wrong first line", "category": "configuration"},
    {"id": "H2", "statement": "table.js reads items, the file has entries", "category": "application"},
]


def change(name: str, path: str, old: str, new: str) -> dict[str, object]:
    changes = [{"kind": "edit", "path": path, "old": old, "new": new}]
    return {"hypothesis_id": name, "changes": changes, "expect": "passes"}


async def _investigate(root: Path, store: EventStore, model: FakeProvider) -> Investigation:
    request = Request(command="node table.js", setup=(), regression=())
    return await reproduce(
        root, request, store, limits=SandboxLimits(), log=print, agent=model, budget=ExperimentBudget()
    )


def _nothing_is_left(store: EventStore, found: Investigation) -> None:
    for event in store.events(found.id):
        if "container" in event.data:
            assert not container_exists(str(event.data["container"]))
        if event.type == "environment_prepared":
            assert not docker("image", "ls", "--quiet", str(event.data["image"]))


def test_an_investigation_that_changes_its_mind(tmp_path: Path) -> None:
    root = make_repo(tmp_path / "ink-table", FILES)
    model = FakeProvider(
        call("propose_hypotheses", hypotheses=HYPOTHESES),
        call("test_change", **change("H1", "rows.json", '"ink"', '"pen"')),
        call("read_output", output_id="exp1-target"),
        call("test_change", **change("H2", "table.js", "rows.items", "rows.entries")),
        call(
            "finish", conclusion="diagnosis", hypothesis_id="H2", explanation="Other key.", evidence=["exp2"]
        ),
    )
    with EventStore(tmp_path / "db") as store:
        found = asyncio.run(_investigate(root, store, model))
        _nothing_is_left(store, found)
    assert "TypeError" in model.received[0]
    assert "exp1 for H1: original_failure, prediction contradicted" in model.received[2]
    assert "exp2 for H2: target_passes, prediction met" in model.received[4]
    assert found.diagnosis and found.diagnosis.outcome == "intervention_validated"
    assert [state.status for state in found.hypotheses] == ["weakened", "intervention_validated"]
    assert exit_code(found) == 1
    assert (root / "table.js").read_text() == FILES["table.js"]


def test_cancelling_while_the_model_thinks_removes_everything(tmp_path: Path) -> None:
    root = make_repo(tmp_path / "ink-table", FILES)

    async def main(store: EventStore) -> None:
        asked = asyncio.Event()

        class Slow(FakeProvider):
            async def send(self, message: Message) -> Turn:
                asked.set()
                await asyncio.sleep(600)
                return await super().send(message)

        task = asyncio.ensure_future(_investigate(root, store, Slow()))
        await asyncio.wait_for(asked.wait(), 120)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    with EventStore(tmp_path / "db") as store:
        asyncio.run(main(store))
        (name,) = {row[0] for row in store._db.execute("SELECT investigation_id FROM events")}
        found = read_investigation(store, name)
        _nothing_is_left(store, found)
    assert found.diagnosis and found.diagnosis.outcome == "cancelled"
    assert found.conclusion and found.conclusion.outcome == "cancelled"
