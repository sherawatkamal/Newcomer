"""From a failing command to a verified patch in real containers, with a fake model."""

import asyncio
import hashlib
from pathlib import Path

import pytest

from newcomer.investigate.report import exit_code
from newcomer.investigate.reproduce import Request, reproduce
from newcomer.investigate.schemas import Investigation, RepairBudget
from newcomer.investigate.store import EventStore
from newcomer.investigate.verify import patches_folder
from newcomer.models.types import Turn
from newcomer.sandbox.types import SandboxLimits
from tests.fakes import FakeProvider, call
from tests.helpers import container_exists, git, make_repo

FILES = {
    "price.py": "def total(prices, tax=0):\n    return sum(prices) * tax\n\n\ndef count(prices):\n"
    "    return len(prices)\n",
    "test_price.py": "import unittest\n\nfrom price import count, total\n\n\n"
    "class PriceTest(unittest.TestCase):\n"
    "    def test_total(self):\n        self.assertEqual(total([2, 3]), 5)\n\n"
    "    def test_with_tax(self):\n        self.assertEqual(total([10], 0.5), 5)\n\n"
    "    def test_count(self):\n        self.assertEqual(count([2, 3]), 2)\n",
}
FAILING = "python -m unittest test_price.PriceTest.test_total"


def suspect() -> Turn:
    names = [("H1", "tax is 0 by default"), ("H2", "sum is wrong")]
    return call(
        "propose_hypotheses",
        hypotheses=[{"id": i, "statement": text, "category": "application"} for i, text in names],
    )


def edit(old: str, new: str) -> dict[str, str]:
    return {"path": "price.py", "old": old, "new": new}


def attempt(old: str, new: str) -> Turn:
    changes = [{"kind": "edit", **edit(old, new)}]
    return call("test_change", hypothesis_id="H1", changes=changes, expect="passes")


def claim() -> Turn:
    return call(
        "finish",
        conclusion="diagnosis",
        hypothesis_id="H1",
        explanation="Times 0.",
        evidence=["exp1"],
    )


def _run(
    tmp_path: Path, model: FakeProvider, attempts: int = 3, by_name: bool = False
) -> tuple[Investigation, Path]:
    """Compares the tests by number, as `unittest` doesn't name them, or by name with pytest."""
    root = make_repo(tmp_path / "prices", FILES)
    before = git(root, "status", "--porcelain")
    setup = ("pip install pytest==8.4.2",) if by_name else ()
    suite = "python -m pytest" if by_name else "python -m unittest"
    request = Request(command=FAILING, setup=setup, regression=(suite,))
    with EventStore(tmp_path / "db") as store:
        found = asyncio.run(
            reproduce(
                root, request, store, limits=SandboxLimits(), log=print, agent=model,
                repair_budget=RepairBudget(max_attempts=attempts),
            )
        )  # fmt: skip
        for event in store.events(found.id):
            if "container" in event.data:
                assert not container_exists(str(event.data["container"]))
    assert git(root, "status", "--porcelain") == before, "the user's files are never touched"
    return found, root


@pytest.mark.parametrize(
    ("by_name", "outcome", "code"), [(True, "verified", 0), (False, "target_resolved", 3)]
)
def test_validated_edits_are_verified_as_they_are(
    tmp_path: Path, by_name: bool, outcome: str, code: int
) -> None:
    model = FakeProvider(suspect(), attempt("tax=0", "tax=1"), claim())
    found, root = _run(tmp_path, model, by_name=by_name)
    assert found.repair_outcome and found.repair_outcome.outcome == outcome, found.repair_outcome
    assert exit_code(found) == code
    (state,) = found.repairs
    assert state.candidate.source == "experiment" and state.patch and state.result
    file = patches_folder(tmp_path / "db") / state.patch.file
    assert hashlib.sha256(file.read_bytes()).hexdigest() == state.result.patch_sha256
    git(root, "apply", str(file))
    assert "tax=1" in (root / "price.py").read_text()


def test_a_regression_is_rejected_and_the_model_corrects_it(tmp_path: Path) -> None:
    """The validated change passes the failing command, but breaks another test, as the numbers show."""
    model = FakeProvider(
        suspect(),
        attempt("sum(prices) * tax", "sum(prices)"),
        claim(),
        call("propose_repair", explanation="No tax is a factor of 1.", edits=[edit("tax=0", "tax=1")]),
    )
    found, _ = _run(tmp_path, model)
    told = model.received[3]
    assert "RESULT OF fix1: rejected" in told and "test_with_tax" in told
    verdicts = [state.result.verdict for state in found.repairs if state.result]
    assert verdicts == ["rejected", "target_resolved"]
    assert found.repair_outcome and found.repair_outcome.candidate_id == "fix2"


def test_when_every_attempt_fails_the_diagnosis_remains(tmp_path: Path) -> None:
    model = FakeProvider(
        suspect(),
        attempt("sum(prices) * tax", "sum(prices)"),
        claim(),
        call("propose_repair", explanation="Two.", edits=[edit("tax=0", "tax=2")]),
    )
    found, _ = _run(tmp_path, model, attempts=2)
    assert found.repair_outcome and found.repair_outcome.outcome == "budget_exhausted"
    assert found.diagnosis and found.diagnosis.outcome == "intervention_validated"
    assert exit_code(found) == 1
