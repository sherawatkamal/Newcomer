"""The command line itself. What the commands do is tested elsewhere."""

import argparse
import asyncio
from pathlib import Path

import pytest

from newcomer import cli
from newcomer.cli_common import EXIT_ERROR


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


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        ([], "a path and --command are needed"),
        (["repo"], "a path and --command are needed"),
        (["repo", "--show", "inv-1"], "--show takes no path"),
        (["repo", "--command", "x", "--json"], "--json only works with --show"),
        (["repo", "--command", "x", "--setup", "a", "--no-setup"], "not allowed with"),
        (["repo", "--command", "x", "--timeout", "0"], "positive number"),
    ],
)
def test_investigate_explains_wrong_arguments(
    parsed: list[argparse.Namespace], capsys: pytest.CaptureFixture[str], arguments: list[str], message: str
) -> None:
    with pytest.raises(SystemExit) as stopped:
        cli.main(["investigate", *arguments])
    assert (stopped.value.code, parsed) == (2, [])
    assert message in capsys.readouterr().err


def test_investigate_checks_the_contract_and_the_repo_before_docker(
    tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    database = ["--database", str(tmp_path / "db")]
    for arguments, message in (
        (["--command", "  "], "must not be empty"),
        (["--command", "x", "--folder", "../other"], "inside the repo"),
        (["--command", "x", "--setup", ""], "must not be empty"),
        (["--command", "x"], "not a git repository"),
    ):
        assert cli.main(["investigate", str(tmp_path), *arguments, *database]) == EXIT_ERROR
        assert message in capfd.readouterr().err
    missing = ["investigate", "--show", "inv-1", "--database"]
    assert cli.main([*missing, str(tmp_path / "none")]) == EXIT_ERROR
    assert "no saved investigations" in capfd.readouterr().err
    assert cli.main([*missing, str(tmp_path / "db")]) == EXIT_ERROR
    assert "There is no investigation inv-1" in capfd.readouterr().err


def test_report_still_has_its_own_options(tmp_path: Path, capfd: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["report", str(tmp_path / "missing.json")]) == EXIT_ERROR
    assert "Can't read" in capfd.readouterr().err
