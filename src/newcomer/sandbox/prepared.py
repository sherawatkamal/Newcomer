"""Temporary images: a container with everything installed, saved so that others can start from it.

One belongs to a single investigation and is removed when that ends. If Newcomer is
killed first, a later run removes it once it has expired.
"""

import asyncio
import re
import secrets
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass

from newcomer.sandbox.container import EXPIRES_LABEL, remove_expired_containers
from newcomer.sandbox.docker_cli import docker, docker_ok, uninterrupted
from newcomer.sandbox.types import Sandbox

REPOSITORY = "newcomer-prepared"
LABEL = "dev.newcomer.prepared"
INVESTIGATION_LABEL = "dev.newcomer.investigation"
SNAPSHOT_LABEL = "dev.newcomer.snapshot"
SAVE_TIMEOUT_SECONDS = 120
REMOVE_TIMEOUT_SECONDS = 30


@dataclass(frozen=True)
class PreparedImage:
    name: str
    image_id: str
    """Start containers from this. Unlike a name, it can't come to mean another image."""
    investigation_id: str
    snapshot_sha256: str


@asynccontextmanager
async def prepared_image(
    sandbox: Sandbox, *, investigation_id: str, snapshot_sha256: str, lifetime_seconds: int
) -> AsyncIterator[PreparedImage]:
    """Saves a container as an image, and removes the image at the end.

    Save it before anything experimental runs in the container. Everything in the
    container is kept, also its shell's folder and variables, but no running processes.
    Dispose of all containers started from the image before leaving this block.
    """
    for value in (investigation_id, snapshot_sha256):
        if not re.fullmatch(r"[A-Za-z0-9_-]+", value):  # it becomes part of a Dockerfile instruction
            raise ValueError(f"not a valid id: {value!r}")
    # We choose the name, so the image can be removed even if saving it fails halfway.
    name = f"{REPOSITORY}:{secrets.token_hex(6)}"
    labels = {
        LABEL: "1",
        EXPIRES_LABEL: str(int(time.time()) + lifetime_seconds),  # replaces the container's own
        INVESTIGATION_LABEL: investigation_id,
        SNAPSHOT_LABEL: snapshot_sha256,
    }
    changes = [f"--change=LABEL {key}={value}" for key, value in labels.items()]
    try:
        # Not interruptible: docker would finish the image after we stopped looking for it.
        await uninterrupted(
            asyncio.wait_for(docker_ok("commit", *changes, sandbox.name, name), SAVE_TIMEOUT_SECONDS)
        )
        image_id = await docker_ok("image", "inspect", "--format", "{{.Id}}", name)
        yield PreparedImage(name, image_id, investigation_id, snapshot_sha256)
    finally:
        await uninterrupted(_remove_image(name))


async def _remove_image(name: str) -> None:
    """Removes an image and waits until docker agrees that it is gone.

    Never forced: that would only take the name away from an image that is in use.
    """
    detail = "docker did not answer"
    try:
        async with asyncio.timeout(REMOVE_TIMEOUT_SECONDS):
            while True:
                removed = await docker("image", "rm", name)
                check = await docker("image", "inspect", "--format", "{{.Id}}", name)
                if check.exit_code != 0 and re.search("no such image", check.output.stderr, re.I):
                    return
                detail = (removed.output.stderr or check.output.stderr).strip()
                await asyncio.sleep(0.5)
    except TimeoutError:
        raise RuntimeError(
            f"Could not remove image {name}: {detail}\nRemove it yourself with: docker image rm {name}"
        ) from None


async def remove_expired_images() -> list[str]:
    """Removes leftovers from runs that were killed. Skips images that a container still uses."""
    listing = await docker_ok(
        "image", "ls", "--filter", f"label={LABEL}", "--format", "{{.Repository}}:{{.Tag}}", REPOSITORY
    )
    removed = []
    for name in listing.splitlines():
        expires = await docker(
            "image", "inspect", "--format", f'{{{{index .Config.Labels "{EXPIRES_LABEL}"}}}}', name
        )
        text = expires.output.stdout.strip()
        if text.isdigit() and int(text) < time.time() and (await docker("image", "rm", name)).exit_code == 0:
            removed.append(name)
    return removed


async def remove_leftovers() -> list[str]:
    """Containers first, because an image can't be removed while a container uses it."""
    containers = await remove_expired_containers()
    images = await remove_expired_images()
    return [f"container {name}" for name in containers] + [f"image {name}" for name in images]
