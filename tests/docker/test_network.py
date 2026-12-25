import asyncio
import http.server
import json
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest

from newcomer.sandbox.container import create_sandbox
from newcomer.sandbox.image import ensure_image
from newcomer.sandbox.prepared import prepared_image
from newcomer.sandbox.types import SandboxLimits
from tests.helpers import Cli, docker, make_repo


class Hello(http.server.BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"HOST-SERVICE")

    def log_message(self, format: str, *args: object) -> None:
        pass


@pytest.fixture
def host_port() -> Iterator[int]:
    """A service that listens only on this computer's localhost, as Ollama does."""
    with http.server.ThreadingHTTPServer(("127.0.0.1", 0), Hello) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        yield server.server_port
        server.shutdown()


def test_the_container_cannot_reach_services_on_this_computer(tmp_path: Path, host_port: int) -> None:
    root = make_repo(tmp_path, {"a": "1"})
    probe = (
        f"for h in host.docker.internal gateway.docker.internal 192.168.65.254 172.17.0.1; do"
        f" curl -s -m 4 http://$h:{host_port}; done; echo; "
    )
    checks = (
        "(python3 -m http.server 8123 >/dev/null 2>&1 &); sleep 1;"
        " curl -s -o /dev/null -w 'inside %{http_code}\\n' localhost:8123;"
        " curl -s -o /dev/null -w 'internet %{http_code}\\n' https://pypi.org/simple/six/;"
        " apt-get update -qq && apt-get install -y -qq nftables >/dev/null 2>&1;"
        " nft flush ruleset 2>/dev/null && echo TAMPERED; "
    )
    result = Cli(root, "--run", probe + checks + probe).finish()
    assert "HOST-SERVICE" not in result.stdout
    assert "TAMPERED" not in result.stdout
    assert "inside 200" in result.stdout
    assert "internet 200" in result.stdout

    if "Docker Desktop" in docker("info", "--format", "{{.OperatingSystem}}"):
        # Prove the check means something: without our rules, the service is reachable.
        image = docker("images", "newcomer-sandbox", "--format", "{{.Repository}}:{{.Tag}}").split()[0]
        open_probe = f"curl -s -m 4 http://host.docker.internal:{host_port}"
        assert docker("run", "--rm", image, "bash", "-c", open_probe) == "HOST-SERVICE"


def test_a_container_from_a_prepared_image_is_just_as_closed(host_port: int) -> None:
    limits = SandboxLimits(lifetime_seconds=300)
    probe = f"curl -s -m 4 http://host.docker.internal:{host_port}; echo exit $?"

    async def main() -> None:
        first = await create_sandbox(await ensure_image(print), limits)
        try:
            async with prepared_image(
                first, investigation_id="x", snapshot_sha256="x", lifetime_seconds=300
            ) as image:
                clone = await create_sandbox(image.image_id, limits)
                try:
                    answer = (await clone.exec(probe, timeout_seconds=30)).stdout
                    internet = "curl -s -o /dev/null -w '%{http_code}' https://pypi.org/simple/six/"
                    online = (await clone.exec(internet, timeout_seconds=30)).stdout
                    host = json.loads(docker("inspect", clone.name))[0]["HostConfig"]
                finally:
                    await clone.dispose()
        finally:
            await first.dispose()
        assert "HOST-SERVICE" not in answer and "exit 0" not in answer
        assert online == "200"
        assert (host["CapDrop"], host["SecurityOpt"], host["Privileged"]) == (
            ["ALL"],
            ["no-new-privileges"],
            False,
        )

    asyncio.run(main())
