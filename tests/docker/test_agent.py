"""The shell and the whole README test in real containers, with a fake model."""

import asyncio
import re
from collections.abc import Awaitable, Callable
from pathlib import Path

from newcomer.agent.newcomer import AgentLimits
from newcomer.agent.run import TestReport, test_readme
from newcomer.models.types import Turn
from newcomer.repo.archive import tar_stream
from newcomer.repo.snapshot import read_entries, snapshot_repo
from newcomer.sandbox.container import create_sandbox
from newcomer.sandbox.image import ensure_image
from newcomer.sandbox.session import ShellSession
from newcomer.sandbox.types import SandboxLimits
from tests.fakes import FakeProvider, call, finish, review, run, start
from tests.fixture_repos import fixture_repo
from tests.helpers import STARTED, container_exists, make_repo

LIMITS = SandboxLimits(lifetime_seconds=300)


def in_shell(root: Path, act: Callable[[ShellSession], Awaitable[None]]) -> None:
    async def main() -> None:
        sandbox = await create_sandbox(await ensure_image(print), LIMITS)
        try:
            await sandbox.copy_in(tar_stream(read_entries(snapshot_repo(root))))
            session = ShellSession(sandbox)
            await session.prepare_repo()
            await act(session)
        finally:
            await sandbox.dispose()

    asyncio.run(main())


def test_the_shell_remembers_and_survives(tmp_path: Path) -> None:
    root = make_repo(tmp_path, {"app/a.txt": "1"})

    async def act(session: ShellSession) -> None:
        async def output(command: str, seconds: float = 60) -> str:
            return (await session.run(command, timeout_seconds=seconds)).output.strip()

        log = await output("git log --format='%an <%ae> %s'; git status --short")
        assert log == "Project Author <author@example.com> Initial commit"

        await output("cd app && export COLOR='dark blue' && plain=1")
        assert session.cwd == "app"
        assert await output('echo "$PWD $COLOR $plain"') == "/work/repo/app dark blue 1"

        await output("python3 -m venv /tmp/env")
        await output(". /tmp/env/bin/activate")
        assert await output("which python") == "/tmp/env/bin/python"
        await output("deactivate")
        assert await output("which python") != "/tmp/env/bin/python"

        # None of these may end the session or hang it.
        assert (await session.run("exit 3", timeout_seconds=60)).exit_code == 3
        assert (await session.run("cat", timeout_seconds=60)).exit_code == 0
        slow = await session.run("echo before; sleep 60", timeout_seconds=2)
        assert (slow.exit_code, slow.output.strip()) == (None, "before\nTerminated")
        assert slow.seconds < 15
        assert await output("echo $COLOR") == "dark blue"

        await output("mise use -g node@22", 240)
        assert (await output("node --version")).startswith("v22.")

    in_shell(root, act)


def test_background_servers_and_urls(tmp_path: Path) -> None:
    root = make_repo(tmp_path, {"index.html": "<p>hi</p>"})

    async def act(session: ShellSession) -> None:
        server = await session.start("python3 -m http.server 4000", 1)
        assert await session.is_running(server)
        page = await session.request("http://localhost:4000", wait_seconds=10)
        assert (page.status, page.body) == (200, "<p>hi</p>")
        assert (await session.request("http://localhost:4000/no")).status == 404
        assert (await session.request("http://localhost:4001")).status is None
        assert (await session.request("https://pypi.org/")).status is None
        assert "GET / " in await session.background_output(server)

        crashed = await session.start("echo oops; exit 7", 2)
        assert not await session.is_running(crashed)
        assert await session.exit_code(crashed) == 7
        assert await session.background_output(crashed) == "oops"

    in_shell(root, act)


def test_servers_run_as_normal_commands_are_stopped_early(tmp_path: Path) -> None:
    server = "import http.server as h; print('Listening on http://localhost:4000', flush=True)"
    server += "; h.HTTPServer(('', 4000), h.BaseHTTPRequestHandler).serve_forever()\n"
    root = make_repo(tmp_path, {"server.py": server, "talk.py": "print('Listening on port 4001')"})

    async def act(session: ShellSession) -> None:
        stopped = await session.run("export A=1; python3 server.py", timeout_seconds=120)
        assert (stopped.is_server, stopped.exit_code) == (True, None)
        assert stopped.seconds < 30
        assert "Listening on http://localhost:4000" in stopped.output
        assert not await session.listens_on(4000)
        assert (await session.run("echo ok", timeout_seconds=20)).output == "ok\n"

        # Neither of these is a server: one ends, the other only says so.
        assert (await session.run("python3 talk.py", timeout_seconds=20)).exit_code == 0
        only_words = await session.run("python3 -u talk.py; sleep 60", timeout_seconds=14)
        assert (only_words.is_server, only_words.exit_code) == (False, None)

    in_shell(root, act)


def test_a_server_runs_to_its_time_limit_when_the_watcher_is_off(tmp_path: Path) -> None:
    server = "import http.server as h; print('Listening on http://localhost:4000', flush=True)"
    server += "; h.HTTPServer(('', 4000), h.BaseHTTPRequestHandler).serve_forever()\n"
    root = make_repo(tmp_path, {"server.py": server})

    async def act(session: ShellSession) -> None:
        # The watcher would have stopped it after about 9 seconds.
        result = await session.run("python3 server.py", timeout_seconds=14, stop_servers=False)
        assert (result.is_server, result.exit_code) == (False, None)
        assert result.seconds >= 14
        assert "Listening on http://localhost:4000" in result.output
        failed = await session.run("echo why; exit 3", timeout_seconds=20, stop_servers=False)
        assert (failed.exit_code, failed.output, failed.truncated) == (3, "why\n", False)

    in_shell(root, act)


def test_the_last_line_of_very_long_output_is_kept(tmp_path: Path) -> None:
    async def act(session: ShellSession) -> None:
        command = "echo FIRST LINE; seq 400000; echo LAST LINE; exit 1"
        result = await session.run(command, timeout_seconds=60)
        assert (result.exit_code, result.truncated) == (1, True)
        assert result.output.startswith("FIRST LINE\n1\n2\n")
        assert result.output.endswith("\n400000\nLAST LINE\n")
        assert re.search(r"\n\[\.\.\. \d+ characters removed \.\.\.\]\n", result.output)

    in_shell(make_repo(tmp_path, {"a": "1"}), act)


def test_new_files_stay_in_their_folder_and_overwrite_nothing(tmp_path: Path) -> None:
    root = make_repo(tmp_path, {"notes/old.md": "old"})

    async def act(session: ShellSession) -> None:
        await session.run("ln -s /etc linked; ln -s /tmp/nowhere notes/dangling.md", timeout_seconds=20)
        repo = "/work/repo"
        assert await session.why_not_create([f"{repo}/notes/new.md"]) == ""
        assert "already exists" in await session.why_not_create([f"{repo}/notes/old.md"])
        assert "already exists" in await session.why_not_create([f"{repo}/notes/dangling.md"])
        assert "link to another place" in await session.why_not_create([f"{repo}/linked/new.md"])
        assert "doesn't exist" in await session.why_not_create([f"{repo}/missing/new.md"])

    in_shell(root, act)


def test_repo(root: Path, model: FakeProvider, reviewer: FakeProvider) -> TestReport:
    lines: list[str] = []
    report = asyncio.run(
        test_readme(
            root, model, reviewer, sandbox_limits=LIMITS, agent_limits=AgentLimits(), log=lines.append
        )
    )
    names = re.findall(STARTED, "\n".join(lines))
    assert len(names) == (1 if report.replayed is None else 2)
    assert not any(container_exists(name) for name in names)
    return report


test_repo.__test__ = False  # type: ignore[attr-defined]


def test_a_good_repo_passes(tmp_path: Path) -> None:
    model = FakeProvider(
        run("npm install"),
        start("npm start"),
        call("check_url", url="http://localhost:3000"),
        finish("passed", [3]),
    )
    reviewer = FakeProvider(review("Open http://localhost:3000 to see the list of notes", 2))
    report = test_repo(fixture_repo(tmp_path, "margin-notes"), model, reviewer)
    assert (report.verdict.result, report.replayed) == ("passed", None)
    assert report.models["newcomer"]["seed"] == report.models["reviewer"]["seed"] == 7


def test_a_broken_repo_is_stuck_and_the_failure_is_repeated(tmp_path: Path) -> None:
    model = FakeProvider(run("npm install"), start("npm run serve"), finish("stuck"))
    reviewer = FakeProvider(
        review(
            "Start the service",
            2,
            cause="readme",
            project_worked=False,
            problem="Wrong.",
        )
    )
    report = test_repo(fixture_repo(tmp_path, "tripcalc"), model, reviewer)
    assert report.replayed is True
    assert (report.verdict.result, report.verdict.stuck_at) == ("stuck", "npm run serve")


def test_an_edit_during_the_run_does_not_reach_the_second_container(tmp_path: Path) -> None:
    root = fixture_repo(tmp_path, "tripcalc")

    def fix_it_on_disk(_: object) -> Turn:
        package = root / "package.json"
        text = package.read_text()
        assert text.count('"scripts": {') == 1
        package.write_text(text.replace('"scripts": {', '"scripts": {"serve": "sleep 60",'))
        return finish("stuck")

    model = FakeProvider(run("npm install"), start("npm run serve"), fix_it_on_disk)
    reviewer = FakeProvider(
        review("Start the service", 2, cause="readme", project_worked=False, problem="Wrong.")
    )
    assert test_repo(root, model, reviewer).replayed is True
