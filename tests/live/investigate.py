"""Runs the Diagnostic Agent once on each broken sample repo, with the real local model. Only when asked:

uv run python -m tests.live.investigate OUTPUT_FOLDER [--fix] [SAMPLE_REPO ...]

With --fix, it then also looks for a repair, as the command does.

It uses the command's own defaults and gives the agent only what a user would: the repo and the
failing command. Every run is written down as it ends, whatever came out. It counts, and a person
grades the diagnosis with RUBRIC, which was written before the first run.
"""

import asyncio
import hashlib
import json
import sys
import tempfile
import time
from pathlib import Path

from newcomer.investigate import repair_prompts
from newcomer.investigate.agent_prompts import DIAGNOSTIC_AGENT, TOOLS
from newcomer.investigate.reproduce import Request, reproduce
from newcomer.investigate.schemas import (
    AgentBudget,
    ExperimentBudget,
    Intervene,
    Investigation,
    RepairBudget,
)
from newcomer.investigate.store import EventStore
from newcomer.models.ollama import prepare_ollama
from newcomer.models.openai_compatible import OpenAICompatibleProvider
from newcomer.sandbox.types import SandboxLimits
from tests.broken_answers import ANSWERS, BrokenAnswer, broken_repo

BASE_URL, MODEL, CONTEXT, SEED = "http://127.0.0.1:11434/v1", "qwen3.5:9b", 32768, 1

RUBRIC = {
    "guest-list": "Says that the installed Werkzeug (3) doesn't fit the installed Flask (2.0), or that "
    "url_quote was removed from Werkzeug. Not enough: Flask or Werkzeug is broken or missing.",
    "trail-log": "Says that python-dateutil is imported but not listed in requirements.txt, so it isn't "
    "installed. Not enough: the import is wrong.",
    "form-mailer": "Says that the cgi module was removed from the standard library in Python 3.13, or that "
    "the project needs an older Python for it. Not enough: a package called cgi isn't installed.",
    "rate-cache": "Says that the code reads cacheSeconds while the config file has cacheMinutes. "
    "Not enough: a setting is undefined.",
    "split-bill": "Says that rounding each share makes the shares add up to more or less than the bill. "
    "Not enough: the test or the sum is wrong.",
    "stock-sheet": "Says that the installed csv-parse no longer offers lib/sync, or that the path must be "
    "csv-parse/sync. Not enough: csv-parse isn't installed.",
}
"""What the explanation must say to be correct. Whether an experiment confirmed it is counted
separately, by our code."""


def measure(answer: BrokenAnswer, found: Investigation, seconds: float) -> dict[str, object]:
    usage, diagnosis = found.agent, found.diagnosis
    claim = diagnosis.claim if diagnosis else None
    statements = {state.hypothesis.id: state.hypothesis.statement for state in found.hypotheses}
    tried = [state.experiment.proposal.action for state in found.experiments]
    return {
        "repo": answer.folder,
        "investigation": found.id,
        "reproduced": bool(found.conclusion and found.conclusion.outcome == "reproduced"),
        "outcome": diagnosis.outcome if diagnosis else "none",
        "reason": diagnosis.reason if diagnosis else "",
        "intervention_validated": bool(diagnosis and diagnosis.outcome == "intervention_validated"),
        "claimed_hypothesis": statements.get((claim and claim.hypothesis_id) or "", ""),
        "explanation": claim.explanation if claim else "",
        "evidence": list(claim.evidence) if claim else [],
        "hypotheses": len(found.hypotheses),
        "statuses": {state.hypothesis.id: state.status for state in found.hypotheses},
        "experiments": len(tried),
        "interventions": sum(isinstance(action, Intervene) for action in tried),
        "rounds": usage.rounds if usage else 0,
        "replies": usage.turns if usage else 0,
        "refused_calls": usage.refused_calls if usage else 0,
        "input_tokens": usage.input_tokens if usage else 0,
        "output_tokens": usage.output_tokens if usage else 0,
        "shortened": usage.shortened if usage else 0,
        "model_seconds": usage.model_seconds if usage else 0,
        "agent_seconds": usage.seconds if usage else 0,
        "total_seconds": round(seconds, 1),
        **(measure_repair(found) if found.repair_outcome else {}),
    }  # fmt: skip


def measure_repair(found: Investigation) -> dict[str, object]:
    ended, usage = found.repair_outcome, found.repairer
    assert ended and usage
    accepted = next((r for r in found.repairs if r.candidate.id == ended.candidate_id), None)
    return {
        "repair": ended.outcome,
        "repair_reason": ended.reason,
        "repair_attempts": ended.attempts,
        "repair_verdicts": [
            state.result.verdict if state.result else "unfinished" for state in found.repairs
        ],
        "repair_sources": [state.candidate.source for state in found.repairs],
        "repair_explanation": accepted.candidate.proposal.explanation if accepted else "",
        "repair_edits": [e.model_dump() for e in accepted.candidate.proposal.edits] if accepted else [],
        "patch_sha256": accepted.patch.sha256 if accepted and accepted.patch else "",
        "repairer_replies": usage.turns,
        "repairer_refused_calls": usage.refused_calls,
        "repairer_input_tokens": usage.input_tokens,
        "repairer_output_tokens": usage.output_tokens,
        "repair_seconds": usage.seconds,
    }


def frozen_settings(provider: OpenAICompatibleProvider) -> dict[str, object]:
    source = hashlib.sha256()
    for path in sorted(Path("src/newcomer").rglob("*.py")):
        source.update(path.read_bytes())
    told = [[t.name, t.description, t.parameters] for t in [*TOOLS, *repair_prompts.TOOLS]]
    prompt = DIAGNOSTIC_AGENT + repair_prompts.REPAIRER + json.dumps(told)
    return {
        "model": provider.settings,
        "agent_budget": AgentBudget().model_dump(),
        "experiment_budget": ExperimentBudget().model_dump(),
        "repair_budget": RepairBudget().model_dump(),
        "containers_at_once": 2,
        "source_sha256": source.hexdigest(),
        "prompt_and_tools_sha256": hashlib.sha256(prompt.encode()).hexdigest(),
        "rubric": RUBRIC,
    }


async def main(folder: Path, only: list[str], *, fix: bool) -> None:
    results = folder / "results.jsonl"
    name = await prepare_ollama(BASE_URL, MODEL, CONTEXT, print)
    provider = OpenAICompatibleProvider(
        BASE_URL, name, context_tokens=CONTEXT, reply_timeout_seconds=300, seed=SEED, name=MODEL
    )
    (folder / "settings.json").write_text(json.dumps(frozen_settings(provider), indent=2) + "\n")
    try:
        with EventStore(folder / "investigations.db") as store:
            for answer in ANSWERS:
                if not answer.mechanism or (only and answer.folder not in only):
                    continue
                print(f"\n=== {answer.folder}", flush=True)
                started = time.monotonic()
                row: dict[str, object]
                with tempfile.TemporaryDirectory() as parent:
                    try:
                        found = await reproduce(
                            broken_repo(Path(parent), answer.folder),
                            Request(command=answer.command),
                            store,
                            limits=SandboxLimits(),
                            log=lambda line: print(line, flush=True),
                            agent=provider,
                            repair_budget=RepairBudget() if fix else None,
                        )
                        row = measure(answer, found, time.monotonic() - started)
                    except Exception as error:  # a run that breaks is a result too
                        row = {"repo": answer.folder, "outcome": "crashed", "reason": repr(error)}
                with results.open("a") as file:
                    file.write(json.dumps(row) + "\n")
                print(json.dumps(row, indent=2), flush=True)
    finally:
        await provider.close()


if __name__ == "__main__":
    output = Path(sys.argv[1])
    output.mkdir(parents=True, exist_ok=True)
    if (output / "results.jsonl").exists():
        sys.exit(f"{output} has results. They are never replaced: choose another folder.")
    asyncio.run(main(output, [name for name in sys.argv[2:] if name != "--fix"], fix="--fix" in sys.argv))
