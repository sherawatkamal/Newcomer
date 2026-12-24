import json
import os
import re
import select
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any


def write(root: Path, files: Mapping[str, str]) -> None:
    for path, content in files.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(content)


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


def make_repo(root: Path, files: Mapping[str, str]) -> Path:
    """Makes `root` a git repo with the given files tracked."""
    write(root, files)
    git(root, "init", "-q")
    git(root, "add", "-A")
    return root


def docker(*args: str) -> str:
    return subprocess.run(["docker", *args], check=True, capture_output=True, text=True).stdout.strip()


def container_exists(name: str) -> bool:
    return docker("ps", "--all", "--quiet", "--filter", f"name=^/{name}$") != ""


def inspect(name: str) -> dict[str, Any]:
    info: list[dict[str, Any]] = json.loads(docker("inspect", name))
    return info[0]


@dataclass
class Finished:
    code: int
    stdout: str
    stderr: str


class Cli:
    """Runs the real command in its own process group, like a job in a terminal."""

    def __init__(self, *args: str | Path, env: Mapping[str, str] | None = None, read: bool = True) -> None:
        self.process = subprocess.Popen(
            [sys.executable, "-m", "newcomer", *map(str, args)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env={**os.environ, **(env or {})},
            start_new_session=True,
        )
        assert self.process.stdout and self.process.stderr
        self._pipes = {"stdout": self.process.stdout, "stderr": self.process.stderr}
        self._data = {"stdout": b"", "stderr": b""}
        self._close = {"stdout": False, "stderr": False}
        self._threads = [
            threading.Thread(target=self._read, args=(name,), daemon=True) for name in self._pipes
        ]
        if read:
            for thread in self._threads:
                thread.start()

    def _read(self, name: str) -> None:
        with self._pipes[name] as pipe:
            while not self._close[name]:
                if select.select([pipe], [], [], 0.05)[0]:
                    chunk = os.read(pipe.fileno(), 65536)
                    if not chunk:
                        return
                    self._data[name] += chunk

    def close_stdout(self) -> None:
        self._close["stdout"] = True

    def text(self, name: str) -> str:
        return self._data[name].decode()

    def until(self, pattern: str) -> re.Match[str]:
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            running = self.process.poll() is None
            if match := re.search(pattern, self.text("stdout") + self.text("stderr")):
                return match
            if not running:
                break
            time.sleep(0.05)
        raise AssertionError(f"never saw {pattern}:\n{self.text('stdout')}{self.text('stderr')}")

    def signal_group(self, number: signal.Signals) -> None:
        os.killpg(self.process.pid, number)

    def finish(self, timeout: float = 120) -> Finished:
        try:
            code = self.process.wait(timeout)
        except subprocess.TimeoutExpired:
            self.process.terminate()
            raise
        for thread in self._threads:
            if thread.ident is not None:
                thread.join()
        return Finished(code, self.text("stdout"), self.text("stderr"))


STARTED = r"Container (newcomer-[0-9a-f]+) started"


def assert_removed(run: Cli, act: Callable[[], None] = lambda: None) -> Finished:
    """Waits for READY, checks the container is really there, then lets `act` end the run."""
    name = run.until(STARTED)[1]
    run.until("READY")
    assert container_exists(name), "the container should exist while the command runs"
    act()
    result = run.finish()
    assert not container_exists(name), "the container should be gone afterwards"
    print(f"{name}: existed while running, gone after exit {result.code}")
    return result
