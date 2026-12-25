import asyncio
import json
import os
import re
import signal
import threading
import time
from pathlib import Path

import pytest

from newcomer.sandbox.container import create_sandbox, remove_expired_containers
from newcomer.sandbox.image import ensure_image
from newcomer.sandbox.types import SandboxLimits
from tests.helpers import (
    STARTED,
    Cli,
    assert_removed,
    container_exists,
    docker,
    git,
    inspect,
    make_repo,
    write,
)


@pytest.fixture(scope="session", autouse=True)
def image() -> str:
    return asyncio.run(ensure_image(print))


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "repo").mkdir()
    return make_repo(tmp_path / "repo", {"a": "1"})


def test_streams_output_while_the_command_is_still_running(repo: Path) -> None:
    run = Cli(repo, "--run", "echo FIRST; sleep 3; echo SECOND")
    run.until("FIRST")
    assert run.process.poll() is None
    assert "SECOND" not in run.text("stdout")
    assert run.finish().stdout == "FIRST\nSECOND\n"


def test_container_is_removed_after_success(repo: Path) -> None:
    assert assert_removed(Cli(repo, "--run", "echo READY; sleep 2")).code == 0


def test_container_is_removed_after_failure_and_the_exit_code_is_passed_on(repo: Path) -> None:
    assert assert_removed(Cli(repo, "--run", "echo READY; sleep 2; exit 7")).code == 7


def test_container_is_removed_after_a_timeout(repo: Path) -> None:
    result = assert_removed(Cli(repo, "--timeout", "3", "--run", "echo READY; sleep 600"))
    assert result.code == 124
    assert "longer than 3s" in result.stderr


def test_container_is_removed_after_ctrl_c(repo: Path) -> None:
    run = Cli(repo, "--run", "echo READY; sleep 600")
    assert assert_removed(run, lambda: run.signal_group(signal.SIGINT)).code == 130


def test_container_is_removed_when_ctrl_c_is_pressed_repeatedly(repo: Path) -> None:
    run = Cli(repo, "--run", "trap '' INT TERM; echo READY; sleep 600")

    def press_twice() -> None:
        run.signal_group(signal.SIGINT)
        threading.Timer(0.05, run.signal_group, [signal.SIGINT]).start()

    result = assert_removed(run, press_twice)
    assert result.code == 130
    assert "please wait" in result.stderr


def test_ctrl_c_at_any_point_during_startup_leaves_nothing_behind(repo: Path) -> None:
    def ours() -> str:
        # Also finds the helper that sets up the firewall.
        return docker("ps", "--all", "--quiet", "--filter", "label=dev.newcomer.sandbox")

    before = ours()
    for delay in (0.15, 0.25, 0.35, 0.45, 0.5, 0.55, 0.6, 0.7):
        run = Cli(repo, "--run", "sleep 600")
        time.sleep(delay)
        run.signal_group(signal.SIGINT)
        run.finish()
        assert ours() == before, f"leftover container after Ctrl+C at {delay}s"


def test_container_is_removed_when_the_output_pipe_closes(repo: Path) -> None:
    run = Cli(repo, "--run", "echo READY; sleep 2; yes")
    assert assert_removed(run, run.close_stdout).code == 141


def test_ctrl_c_and_timeouts_work_while_the_reader_is_paused(repo: Path) -> None:
    """As in "newcomer ... 2>&1 | less". Nothing reads our output here."""
    stopped = Cli(repo, "--run", "yes", read=False)
    timed_out = Cli(repo, "--run", "yes", "--timeout", "2", read=False)
    time.sleep(4)
    stopped.signal_group(signal.SIGINT)
    assert stopped.finish(timeout=20).code == 130
    assert timed_out.finish(timeout=20).code == 124
    for run in (stopped, timed_out):
        assert run.process.stdout and run.process.stderr
        name = re.search(STARTED, run.process.stderr.read().decode())
        run.process.stdout.close()
        run.process.stderr.close()
        assert name and not container_exists(name[1])


def test_after_kill_9_the_container_expires_or_the_next_run_removes_it(image: str) -> None:
    async def scenario() -> None:
        self_expiring = await create_sandbox(image, SandboxLimits(lifetime_seconds=2))
        assert container_exists(self_expiring.name)
        await asyncio.sleep(5)
        assert not container_exists(self_expiring.name)

        leftover = f"newcomer-test-leftover-{os.getpid()}"
        labels = ["--label", "dev.newcomer.sandbox=1", "--label", "dev.newcomer.expires=1"]
        docker("run", "-d", "--name", leftover, *labels, image, "sleep", "600")
        live = await create_sandbox(image, SandboxLimits())
        try:
            assert await remove_expired_containers() == [leftover]
            assert not container_exists(leftover)
            assert container_exists(live.name), "a live run must not be touched"
        finally:
            await live.dispose()

    asyncio.run(scenario())


def test_only_tracked_files_arrive_and_outside_symlinks_carry_no_data(tmp_path: Path) -> None:
    write(tmp_path / "outside", {"secret.txt": "TOP-SECRET-MARKER"})
    (tmp_path / "repo").mkdir()
    root = make_repo(tmp_path / "repo", {"README.md": "hi", ".gitignore": ".env\n"})
    (root / "leak").symlink_to(tmp_path / "outside/secret.txt")
    git(root, "add", "leak")
    write(root, {".env": "KEY=TOP-SECRET-MARKER", "untracked.txt": "TOP-SECRET-MARKER"})

    command = (
        "ls -A | sort; test -L leak && echo is-link; cat leak; grep -r TOP-SECRET-MARKER /work || echo clean"
    )
    result = Cli(root, "--run", command).finish()
    assert result.stdout == ".gitignore\nREADME.md\nleak\nis-link\nclean\n"
    assert "leak: symlink points outside" in result.stderr


def test_the_container_is_locked_down_and_sees_nothing_from_the_host(repo: Path) -> None:
    run = Cli(
        repo, "--memory", "512", "--cpus", "1", "--processes", "64", "--run", "env; echo READY; sleep 3",
        env={"FAKE_API_KEY": "host-only-value", "HTTP_PROXY": "http://user:host-only-value@proxy.example"},
    )  # fmt: skip
    name = run.until(STARTED)[1]
    run.until("READY")
    info = inspect(name)
    result = run.finish()

    assert "host-only-value" not in result.stdout + json.dumps(info)
    assert info["Mounts"] == []
    host = info["HostConfig"]
    assert host["Privileged"] is False
    assert host["CapDrop"] == ["ALL"]
    assert host["SecurityOpt"] == ["no-new-privileges"]
    assert host["PortBindings"] == {}
    assert host["Memory"] == 512 * 1024 * 1024
    assert host["MemorySwap"] == 512 * 1024 * 1024
    assert host["NanoCpus"] == 1_000_000_000
    assert host["PidsLimit"] == 64


def test_process_memory_and_disk_limits_really_stop_a_command(repo: Path) -> None:
    forks = Cli(repo, "--processes", "50", "--run", "for i in $(seq 200); do sleep 5 & done; wait")
    assert "Resource temporarily unavailable" in forks.finish().stderr

    memory = Cli(repo, "--memory", "128", "--run", "python3 -c 'x = bytearray(1024**3)'")
    assert memory.finish().code == 137

    disk = Cli(repo, "--disk", "100", "--run", "head -c 300M /dev/zero > big; sleep 60").finish()
    assert disk.code == 125
    assert "more than 100 MB of disk" in disk.stderr


def test_apt_npm_and_pip_can_install_packages_under_these_restrictions(repo: Path) -> None:
    command = (
        "apt-get update -qq && apt-get install -y -qq tree >/dev/null && tree --version"
        " && npm install --silent is-odd && ls node_modules"
        " && pip install -q six && python3 -c 'import six; print(\"six\", six.__version__)'"
    )
    result = Cli(repo, "--run", command).finish()
    assert result.code == 0, result.stderr
    assert re.search(r"tree v[\s\S]*is-odd[\s\S]*six \d", result.stdout)


def test_untrusted_output_cannot_send_control_codes_to_the_terminal(repo: Path) -> None:
    command = r"printf '\033]0;owned\007\033[31mred\033[0m\n'"
    assert Cli(repo, "--run", command).finish().stdout == "red\n"
