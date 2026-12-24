import hashlib
from collections.abc import Callable
from importlib.resources import files

from newcomer.sandbox.docker_cli import docker, docker_ok


async def ensure_image(log: Callable[[str], None]) -> str:
    """Returns the sandbox image's tag, building it if this version doesn't exist yet."""
    dockerfile = files("newcomer.sandbox").joinpath("Dockerfile").read_bytes()
    tag = f"newcomer-sandbox:{hashlib.sha256(dockerfile).hexdigest()[:12]}"

    await docker_ok("version", "--format", "{{.Server.Version}}")
    if (await docker("image", "inspect", tag)).exit_code == 0:
        return tag

    log("Building the sandbox image. This happens once and can take a few minutes.")
    # "-" sends only the Dockerfile, so no host files can end up in the image.
    await docker_ok("build", "--tag", tag, "-", stdin=[dockerfile])
    return tag
