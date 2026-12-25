"""A shell in the sandbox that remembers its folder and variables between commands."""

import asyncio
import posixpath
import re
import shlex
import time
from dataclasses import dataclass

from newcomer.sandbox.types import Sandbox, StreamName
from newcomer.terminal import clean

REPO_DIR = "/work/repo"
OUTPUT_DIR = "/tmp/output"
_STATE = "/run/shell-session"

# Every command gets its own bash, which first restores what the last one left
# behind. Unlike one long-lived bash, this survives "exit", timeouts and commands
# that read stdin. Functions are kept too, because virtualenvs and nvm need them.
_RUN = f"""
if [ -f {_STATE}/vars ]; then . {_STATE}/vars; . {_STATE}/functions; fi 2>/dev/null
cd "$(cat {_STATE}/cwd 2>/dev/null || echo {REPO_DIR})" 2>/dev/null || cd {REPO_DIR}
"""
_SAVE = f"""
__save() {{
  mkdir -p {_STATE}
  if [ -f /root/.config/mise/config.toml ]; then
    for dir in $(cd / && mise bin-paths 2>/dev/null | tac); do
      case ":$PATH:" in *":$dir:"*) ;; *) PATH="$dir:$PATH" ;; esac
    done
  fi
  declare -p > {_STATE}/vars; declare -f > {_STATE}/functions; pwd > {_STATE}/cwd
}}
trap __save EXIT
"""


class DiskLimitError(RuntimeError):
    pass


@dataclass(frozen=True)
class ShellResult:
    exit_code: int | None
    """None if it was stopped because it took too long."""
    output: str
    """stdout and stderr together, in the order they were printed."""
    seconds: float
    is_server: bool = False
    """It was stopped early, because it was listening on a port and had nothing more to say."""
    truncated: bool = False
    """The middle of the output was too long to keep."""


@dataclass
class BackgroundProcess:
    step: int
    command: str
    pid: int


@dataclass(frozen=True)
class UrlResponse:
    status: int | None
    """None if nothing answered."""
    body: str
    detail: str = ""


class ShellSession:
    def __init__(self, sandbox: Sandbox) -> None:
        self.sandbox = sandbox
        self.cwd = "."
        """Relative to the project folder."""

    async def prepare_repo(self) -> None:
        """Gives the project a git history of its own. The real one stays on the host."""
        author = "-c user.name='Project Author' -c user.email=author@example.com"
        result = await self.run(
            "git init -q -b main && git config --global --add safe.directory '*'"
            f" && git add -A -f && git {author} commit -q -m 'Initial commit'",
            timeout_seconds=120,
        )
        if result.exit_code != 0:
            raise RuntimeError(f"Could not prepare the project in the container: {result.output}")

    async def run(self, command: str, *, timeout_seconds: float, stop_servers: bool = True) -> ShellResult:
        """Runs one command and waits for it.

        With `stop_servers`, a command that turns out to be a server is stopped early.
        Switch that off where ending a command early would change what is being measured.
        """
        script = f'exec 2>&1\necho $PPID > {_STATE}.pid\n{_RUN}{_SAVE}eval "$1"'
        limit = f"{timeout_seconds:g}"
        started = time.monotonic()
        # "timeout" stops the command inside the container; the outer limit is a backstop.
        inner = shlex.join(["bash", "-c", script, "bash", command])
        watcher = _ServerWatcher(self) if stop_servers else None
        watching = asyncio.create_task(watcher.watch()) if watcher else None
        try:
            result = await self.sandbox.exec(
                f"timeout --kill-after=5 {limit} {inner} < /dev/null",
                timeout_seconds=timeout_seconds + 20,
                on_output=watcher.on_output if watcher else None,
            )
        finally:
            if watching:
                watching.cancel()
                await asyncio.wait({watching})
        seconds = time.monotonic() - started
        if result.stopped_by == "disk-limit":
            raise DiskLimitError("The container used too much disk space.")
        cwd = await self._read(f"cat {_STATE}/cwd 2>/dev/null")
        self.cwd = _relative(cwd.strip())
        output = result.stdout + result.stderr
        if watcher and watcher.stopped:
            return ShellResult(None, output, seconds, is_server=True, truncated=result.truncated)
        timed_out = result.stopped_by == "timeout" or (
            result.exit_code in (124, 137) and seconds >= timeout_seconds
        )
        exit_code = None if timed_out else result.exit_code
        return ShellResult(exit_code, output, seconds, truncated=result.truncated)

    async def why_not_create(self, paths: list[str]) -> str:
        """Why these files must not be created, or "". Looks at the real folder, links included."""
        for path in paths:
            folder = shlex.quote(posixpath.dirname(path))
            name = shlex.quote(path)
            state = await self._read(
                f"if [ -e {name} ] || [ -L {name} ]; then echo exists;"
                f" elif [ ! -d {folder} ]; then echo missing;"
                f' elif [ "$(realpath {folder})" != {folder} ]; then echo outside; else echo ok; fi'
            )
            if state != "ok":
                return {
                    "exists": f"{path} already exists. Choose a new file name.",
                    "missing": f"The folder of {path} doesn't exist.",
                }.get(state, f"The folder of {path} is a link to another place.")
        return ""

    async def listens_on(self, port: int) -> bool:
        """Whether something in the container accepts connections on a port."""
        # State 0A is "listening"; the port is in hexadecimal.
        found = await self._read(
            f"cat /proc/net/tcp /proc/net/tcp6 | grep -cE ':{port:04X} [0-9A-F]+:0000 0A'"
        )
        return found.isdigit() and int(found) > 0

    async def stop_command(self) -> None:
        """Stops the command that run() is waiting for, and everything it started."""
        await self._read(f"kill $(cat {_STATE}.pid)")

    async def start(self, command: str, step: int, *, watch_seconds: float = 6) -> BackgroundProcess:
        """Starts a process that keeps running, and waits a moment to see if it survives."""
        log = f"{OUTPUT_DIR}/step-{step}.txt"
        script = f"exec 2>&1\n{_RUN}trap 'echo $? > {log}.exit' EXIT\neval \"$1\""
        started = await self.sandbox.exec(
            f"mkdir -p {OUTPUT_DIR}; setsid bash -c {shlex.quote(script)} bash {shlex.quote(command)}"
            f" < /dev/null > {log} 2>&1 & echo $!",
            timeout_seconds=20,
        )
        process = BackgroundProcess(step, command, int(started.stdout.strip()))
        deadline = time.monotonic() + watch_seconds
        while time.monotonic() < deadline and await self.is_running(process):  # noqa: ASYNC110
            await asyncio.sleep(0.5)
        return process

    async def is_running(self, process: BackgroundProcess) -> bool:
        return (
            await self._read(f"[ ! -f {self._exit_file(process)} ] && kill -0 {process.pid} && echo yes")
            == "yes"
        )

    async def exit_code(self, process: BackgroundProcess) -> int | None:
        text = await self._read(f"cat {self._exit_file(process)} 2>/dev/null")
        return int(text) if text.isdigit() else None

    async def background_output(self, process: BackgroundProcess) -> str:
        return await self._read(f"tail -c 20000 {OUTPUT_DIR}/step-{process.step}.txt")

    async def request(self, url: str, *, wait_seconds: float = 0) -> UrlResponse:
        """Requests a URL from inside the container. Follows redirects only within it."""
        deadline = time.monotonic() + wait_seconds
        while True:
            response = await self._request_once(url)
            if response.status is not None or time.monotonic() >= deadline:
                return response
            await asyncio.sleep(1)

    async def _request_once(self, url: str, redirects: int = 5) -> UrlResponse:
        if not is_local_url(url):
            return UrlResponse(None, "", "Only URLs on localhost can be requested.")
        result = await self.sandbox.exec(
            "curl --silent --show-error --globoff --max-time 15 --max-filesize 5000000 --output /run/page"
            f" --write-out '%{{http_code}} %{{redirect_url}}' {shlex.quote(url)}",
            timeout_seconds=25,
        )
        status, _, location = result.stdout.partition(" ")
        if result.exit_code != 0 or not status.isdigit() or status == "000":
            return UrlResponse(None, "", result.stderr.strip() or "No answer.")
        if location and redirects and is_local_url(location):
            return await self._request_once(location, redirects - 1)
        return UrlResponse(
            int(status), await self._read("head -c 100000 /run/page 2>/dev/null; rm -f /run/page")
        )

    async def _read(self, command: str) -> str:
        return (await self.sandbox.exec(command, timeout_seconds=20)).stdout.strip()

    @staticmethod
    def _exit_file(process: BackgroundProcess) -> str:
        return f"{OUTPUT_DIR}/step-{process.step}.txt.exit"


_LISTENING = re.compile(
    r"\b(listening|running|serving|started|available|ready|local|open|server)\b[^\n]{0,80}?"
    r"(?:(?:localhost|\d+\.\d+\.\d+\.\d+|\[[0-9a-f:]+\]|\*):|\bport:?\s+|\s:)(\d{2,5})\b",
    re.IGNORECASE,
)
QUIET_SECONDS = 8


class _ServerWatcher:
    """Notices a command that says it is listening on a port, really is, and then falls silent.

    Tests can also start a server for a moment, but they end or keep printing.
    """

    def __init__(self, session: ShellSession) -> None:
        self.stopped = False
        self._session = session
        self._text = ""
        self._last_output = time.monotonic()

    async def on_output(self, text: str, stream: StreamName) -> None:
        self._text = (self._text + text)[-20000:]
        self._last_output = time.monotonic()

    async def watch(self) -> None:
        while True:
            await asyncio.sleep(1)
            ports = {int(match[2]) for match in _LISTENING.finditer(clean(self._text))}
            if not ports or time.monotonic() - self._last_output < QUIET_SECONDS:
                continue
            for port in ports:
                if port < 65536 and await self._session.listens_on(port):
                    self.stopped = True
                    await self._session.stop_command()
                    return


def is_local_url(url: str) -> bool:
    return re.match(r"https?://(localhost|127\.0\.0\.1|0\.0\.0\.0|\[::1\])(:\d+)?([/?#]|$)", url) is not None


def _relative(cwd: str) -> str:
    if cwd == REPO_DIR:
        return "."
    return cwd.removeprefix(REPO_DIR + "/")
