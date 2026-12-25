"""Runs `newcomer investigate --fix` with a real model on the historical failures of public projects.

    uv run python -m tests.live.real check STAGE FOLDER [CASE...]   no model: the historical fix
    uv run python -m tests.live.real run STAGE FOLDER [CASE...]     only when the user asks
    uv run python -m tests.live.real grade STAGE FOLDER [CASE...]   no model: patches and the historical fix

The cases, their contracts and the budgets are in docs/evaluations/STAGE/cases.json, and are
written before the first run. FOLDER holds the clones and all results, and no result is replaced.
"""

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

from newcomer.investigate.schemas import Investigation
from newcomer.investigate.store import EventStore, read_investigation

HERE = Path(__file__).parents[2]
CASES = HERE / "docs/evaluations"


def git(repo: Path, *args: str) -> str:
    # Nothing in a downloaded repo may run on this computer.
    safe = ["git", "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false", "-C", str(repo)]
    return subprocess.run([*safe, *args], check=True, capture_output=True, text=True).stdout


def clone(folder: Path, case: dict[str, Any]) -> Path:
    repo = folder / "repos" / str(case["name"])
    if not repo.exists():
        repo.mkdir(parents=True)
        git(repo, "clone", "-q", "--no-checkout", case["repository"], ".")
    git(repo, "checkout", "-q", case["commit"])
    return repo


def options(case: dict[str, Any], accept: list[str]) -> list[str]:
    given = ["--command", case["command"], "--expect", case["expect"]]
    for option, commands in (("--setup", case["setup"]), ("--check", case["check"]), ("--accept", accept)):
        for command in commands:
            given += [option, command]
    return given


def investigate(repo: Path, database: Path, log: Path, args: list[str]) -> tuple[int, Investigation]:
    command = [sys.executable, "-m", "newcomer", "investigate", str(repo), "--database", str(database), *args]
    done = subprocess.run(command, capture_output=True, text=True, cwd=HERE)
    log.write_text(done.stdout + "\n--- progress ---\n" + done.stderr)
    names = [line.split()[-1] for line in done.stderr.splitlines() if "] Investigation inv-" in line]
    with EventStore(database) as store:
        return done.returncode, read_investigation(store, names[0])


def run(folder: Path, case: dict[str, Any]) -> None:
    results = folder / "results.jsonl"
    if results.exists() and any(json.loads(x)["case"] == case["name"] for x in results.open()):
        sys.exit(f"{case['name']} has a result already, and results are never replaced")
    args = [*options(case, case["accept"]), "--fix"]
    code, found = investigate(clone(folder, case), folder / "real.db", folder / f"{case['name']}.txt", args)
    with results.open("a") as file:
        file.write(json.dumps(summary(case["name"], code, found)) + "\n")
    print(json.dumps(summary(case["name"], code, found), indent=1))


def summary(name: str, code: int, found: Investigation) -> dict[str, Any]:
    diagnosis, repair = found.diagnosis, found.repair_outcome
    agent, repairer = found.agent, found.repairer
    return {
        "case": name,
        "id": found.id,
        "exit_code": code,
        "reproduction": found.conclusion.outcome if found.conclusion else "unfinished",
        "diagnosis": diagnosis.outcome if diagnosis else None,
        "diagnosis_reason": diagnosis.reason if diagnosis else None,
        "validated": [
            one.experiment.id
            for one in found.experiments
            if one.result and (one.result.outcome, one.result.prediction) == ("target_passes", "met")
        ],
        "repair": repair.outcome if repair else None,
        "repair_reason": repair.reason if repair else None,
        "verdicts": [one.result.verdict if one.result else "unfinished" for one in found.repairs],
        "sources": [one.candidate.source for one in found.repairs],
        "patch": next(
            (
                r.patch.file
                for r in found.repairs
                if repair and r.candidate.id == repair.candidate_id and r.patch
            ),
            None,
        ),
        "agent": agent.model_dump(mode="json", exclude={"model"}) if agent else None,
        "repairer": repairer.model_dump(mode="json", exclude={"model"}) if repairer else None,
    }


def grade(folder: Path, case: dict[str, Any], wanted: dict[str, Any], *, patches: bool = True) -> None:
    """With checks that no agent saw. The historical fix must pass them too, or they are wrong."""
    name, repo = case["name"], clone(folder, case)
    fix = [
        {
            "path": path,
            "old": git(repo, "show", f"{case['commit']}:{path}"),
            "new": git(repo, "show", f"{wanted['fix']}:{path}"),
        }
        for path in wanted["files"]
    ]
    repairs = [{"explanation": "the historical fix", "edits": fix}]
    if patches:
        result = next(x for x in map(json.loads, (folder / "results.jsonl").open()) if x["case"] == name)
        with EventStore(folder / "real.db") as store:
            for state in read_investigation(store, result["id"]).repairs:
                edits = [edit.model_dump() for edit in state.candidate.proposal.edits]
                repairs.append({"explanation": state.candidate.id, "edits": edits})
    plan = folder / f"{name}-grading.json"
    plan.write_text(json.dumps({"repairs": repairs}))
    args = [*options(case, [*case["accept"], *wanted["checks"]]), "--repairs", str(plan)]
    kind = "grading" if patches else "check"
    _, found = investigate(repo, folder / f"{kind}.db", folder / f"{name}-{kind}.txt", args)
    if not found.repairs:
        print(f"{name}: {found.conclusion}")
    for state in found.repairs:
        assert state.result
        print(
            f"{name}: {state.candidate.proposal.explanation}: {state.result.verdict}. {state.result.reason}"
        )
        for check in state.result.checks:
            print(f"    {check.name}: {check.result}. {check.detail[:200]}")


def main() -> None:
    what, stage, folder, chosen = sys.argv[1], sys.argv[2], Path(sys.argv[3]), sys.argv[4:]
    folder.mkdir(parents=True, exist_ok=True)
    cases = json.loads((CASES / stage / "cases.json").read_text())["cases"]
    grading = json.loads((CASES / stage / "grading.json").read_text())
    for case in cases:
        if chosen and case["name"] not in chosen:
            continue
        if what == "run":
            run(folder, case)
        elif what in ("grade", "check"):
            grade(folder, case, grading[case["name"]], patches=what == "grade")
        else:
            sys.exit(f"check, run or grade, not {what!r}")


if __name__ == "__main__":
    main()
