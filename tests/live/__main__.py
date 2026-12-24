"""Runs sample repos with the real local model. Only when asked:

uv run python -m tests.live SEED [SAMPLE_REPO ...]

Full logs go to ~/.newcomer/reports/.
"""

import asyncio
import sys
import tempfile
from pathlib import Path

from newcomer.agent.newcomer import AgentLimits
from newcomer.agent.run import TestReport, test_readme
from newcomer.models.ollama import prepare_ollama
from newcomer.models.openai_compatible import OpenAICompatibleProvider
from newcomer.report import save_report
from newcomer.sandbox.types import SandboxLimits
from tests.fixture_answers import FIXTURES, FixtureAnswer
from tests.fixture_repos import fixture_repo

BASE_URL, MODEL, CONTEXT = "http://127.0.0.1:11434/v1", "qwen3.5:9b", 32768


def is_right(fixture: FixtureAnswer, report: TestReport) -> bool:
    if fixture.problem is None:
        return report.verdict.result == "passed"
    expected = fixture.problem
    return (report.verdict.result, report.verdict.stuck_at) == (
        expected.expected_result,
        expected.stuck_at.command,
    )


async def main(seed: int, folders: list[str]) -> None:
    name = await prepare_ollama(BASE_URL, MODEL, CONTEXT, print)
    provider = OpenAICompatibleProvider(
        BASE_URL, name, context_tokens=CONTEXT, reply_timeout_seconds=300, seed=seed, name=MODEL
    )
    try:
        for fixture in FIXTURES:
            if folders and fixture.folder not in folders:
                continue
            print(f"\n=== {fixture.folder}, seed {seed}", flush=True)
            with tempfile.TemporaryDirectory() as parent:
                report = await test_readme(
                    fixture_repo(Path(parent), fixture.folder),
                    provider,
                    provider,
                    sandbox_limits=SandboxLimits(),
                    agent_limits=AgentLimits(),
                    log=lambda line: print(line, flush=True),
                )
            print(f"Full report: {save_report(report)[0]}")
            verdict = report.verdict
            print(f"{'RIGHT' if is_right(fixture, report) else 'WRONG'}: {verdict.result}: {verdict.reason}")
            print(f"stopped at: {verdict.stuck_at or '-'}; {report.seconds:.0f} s;", end=" ")
            print(f"Reviewer tries: {len(report.run.reviewer_answers)}", flush=True)
    finally:
        await provider.close()


asyncio.run(main(int(sys.argv[1]), sys.argv[2:]))
