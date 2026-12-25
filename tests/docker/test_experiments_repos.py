"""Competing experiments on the sample repos, in real containers. No model.

The changes are written here by hand. The engine knows none of them.
"""

from pathlib import Path
from typing import Any

import pytest

from tests.broken_answers import ANSWERS, broken_repo
from tests.docker.investigations import (
    change,
    edit,
    outcomes,
    package,
    results,
    runtime,
    statuses,
    variable,
    with_experiments,
)

# For each repo: a change that fits the cause, and one that fits another explanation.
COMPETING: dict[str, tuple[Any, Any]] = {
    "trail-log": (package("python", "python-dateutil", "2.9.0"), package("python", "tabulate", "0.8.10")),
    "form-mailer": (runtime("python", "3.12"), variable("PYTHONPATH", "formmailer")),
    "rate-cache": (
        edit("config/default.json", '"cacheMinutes": 15', '"cacheSeconds": 900'),
        runtime("node", "22"),
    ),
    "split-bill": (edit("src/split.js", "Math.round", "Math.floor"), runtime("node", "22")),
    "stock-sheet": (package("node", "csv-parse", "4.16.3"), package("node", "csv-parse", "6.1.0")),
}


@pytest.mark.parametrize("folder", COMPETING)
def test_two_explanations(folder: str, tmp_path: Path) -> None:
    (answer,) = [answer for answer in ANSWERS if answer.folder == folder]
    right, wrong = COMPETING[folder]
    case = with_experiments(
        broken_repo(tmp_path, folder), answer.command, [change(right), change(wrong, of="H2")]
    )
    found = case.finish()
    print(case.stdout)
    assert outcomes(found) == ["target_passes", "original_failure"]
    assert statuses(found) == ["intervention_validated", "weakened"]
    # Still a failure without a verified repair.
    assert case.code == 1
    assert "not a verified repair" in " ".join(case.stdout.split())


def test_two_dependencies_and_a_failure_behind_the_failure(tmp_path: Path) -> None:
    root = broken_repo(tmp_path, "guest-list")
    experiments = [
        change(package("python", "Werkzeug", "2.3.8")),
        change(package("python", "pytest", "8.4.2"), of="H2"),
        change(package("python", "werkzeug", "2.0.3"), of="H2"),
        change(package("python", "werkzeug", "2.3.8"), of="H2"),
        change(edit("requirements.txt", "Werkzeug==3.1.3", "Werkzeug==2.3.8")),
    ]
    case = with_experiments(root, "python -m pytest", experiments)
    found = case.finish()
    assert outcomes(found) == [
        "target_passes", "original_failure", "different_failure", "target_passes", "target_passes",
    ]  # fmt: skip
    shared = results(found)[3]
    assert (shared.duplicate_of, shared.prediction) == ("exp1", "met")
    assert found.experiments[3].executions == ()
    # H2 predicted one failure too many, and then the same success as H1.
    assert statuses(found)[0] == "intervention_validated"

    different = results(found)[2]
    assert different.prediction == "undecided"
    assert different.fingerprint and "ast" in different.fingerprint.failures[0].message
    assert different.comparison and different.comparison.result == "different"
    assert "It isn't a repair" in different.reason
    assert "which runs or supports the tests" in " ".join(results(found)[1].limits)
    # An edited list of dependencies counts only once it is installed.
    assert [e.role for e in found.experiments[4].executions] == ["setup", "target"]

    # All from one image, each in a container of its own.
    assert len({state.experiment.prepared_image_id for state in found.experiments}) == 1
    containers = [state.container for state in found.experiments if state.container]
    assert len(set(containers)) == 4
    assert "2.3.8" in (root.parent / "guest-list-plan.json").read_text()
    assert "Werkzeug==3.1.3" in (root / "requirements.txt").read_text(), "the user's repo must not change"
