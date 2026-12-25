import hashlib
from collections.abc import Callable
from importlib.resources import files

from newcomer.sandbox.docker_cli import docker, docker_ok


async def ensure_image(log: Callable[[str], None]) -> str:
    """Returns the sandbox image's tag. Builds what a sandbox needs if it doesn't exist yet."""
    await docker_ok("version", "--format", "{{.Server.Version}}")
    await _build_if_missing(firewall_tag(), "firewall.Dockerfile", log)
    tag = sandbox_tag()
    await _build_if_missing(tag, "Dockerfile", log)
    return tag


def sandbox_tag() -> str:
    return _tag("newcomer-sandbox", "Dockerfile")


def firewall_tag() -> str:
    return _tag("newcomer-firewall", "firewall.Dockerfile")


async def _build_if_missing(tag: str, dockerfile: str, log: Callable[[str], None]) -> None:
    if (await docker("image", "inspect", tag)).exit_code == 0:
        return
    log(f"Building {tag}. This happens once and can take a few minutes.")
    # "-" sends only the Dockerfile, so no host files can end up in the image.
    await docker_ok("build", "--tag", tag, "-", stdin=[_read(dockerfile)])


def _tag(name: str, dockerfile: str) -> str:
    return f"{name}:{hashlib.sha256(_read(dockerfile)).hexdigest()[:12]}"


def _read(dockerfile: str) -> bytes:
    return files("newcomer.sandbox").joinpath(dockerfile).read_bytes()
