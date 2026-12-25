"""The command line itself. What the commands do is tested elsewhere."""

import argparse
import asyncio
from pathlib import Path

import pytest

from newcomer import cli


@pytest.fixture
def parsed(monkeypatch: pytest.MonkeyPatch) -> list[argparse.Namespace]:
    """Replaces the README test, and keeps the arguments it would have got."""
    seen: list[argparse.Namespace] = []

    async def fake_run(args: argparse.Namespace) -> int:
        await asyncio.sleep(0)
        seen.append(args)
        return 0

    monkeypatch.setattr(cli, "_run", fake_run)
    return seen


@pytest.mark.parametrize(
    "path", ["path/to/repo", ".", "./investigate", "./report", "/x/investigate", "investigate-me"]
)
def test_a_plain_path_still_tests_the_readme(parsed: list[argparse.Namespace], path: str) -> None:
    assert cli.main([path]) == 0
    assert (parsed[0].path, parsed[0].run, parsed[0].model) == (path, None, "qwen3.5:9b")


def test_options_may_still_come_before_the_path(parsed: list[argparse.Namespace]) -> None:
    assert cli.main(["--max-steps", "5", "repo", "--run", "investigate"]) == 0
    assert (parsed[0].path, parsed[0].max_steps, parsed[0].run) == ("repo", 5, "investigate")


def test_investigate_says_that_it_is_not_available_yet(
    parsed: list[argparse.Namespace], capfd: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["investigate", "repo", "--command", "pytest"]) == cli.EXIT_ERROR
    assert parsed == []
    message = capfd.readouterr().err
    assert "isn't available yet" in message
    assert "newcomer ./investigate" in message


def test_report_still_has_its_own_options(tmp_path: Path, capfd: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["report", str(tmp_path / "missing.json")]) == cli.EXIT_ERROR
    assert "Can't read" in capfd.readouterr().err
