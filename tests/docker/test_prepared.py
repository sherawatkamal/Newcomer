"""Prepared images and parallel containers, in real Docker. No model."""

import asyncio
import json
import re
from collections.abc import Awaitable, Callable
from pathlib import Path

import pytest

from newcomer.repo.frozen import freeze_repo
from newcomer.sandbox.container import create_sandbox
from newcomer.sandbox.image import ensure_image
from newcomer.sandbox.prepared import PreparedImage, prepared_image, remove_expired_images, remove_leftovers
from newcomer.sandbox.session import ShellSession
from newcomer.sandbox.slots import SandboxSlots, open_slots
from newcomer.sandbox.types import SandboxLimits
from tests.helpers import docker, inspect, make_repo

LIMITS = SandboxLimits(lifetime_seconds=300)


def ours() -> set[str]:
    """Every container and temporary image of ours that exists now."""
    containers = docker("ps", "--all", "--quiet", "--filter", "label=dev.newcomer.sandbox")
    images = docker("image", "ls", "--quiet", "--filter", "label=dev.newcomer.prepared")
    return {*containers.split(), *images.split()}


@pytest.fixture(autouse=True)
def nothing_left_behind() -> object:
    before = ours()
    yield
    assert ours() == before


def with_prepared(
    root: Path, setup: str, act: Callable[[PreparedImage, SandboxSlots], Awaitable[None]]
) -> None:
    """Prepares a container, saves it, removes it, and then calls `act` with the image."""

    async def main() -> None:
        base = await ensure_image(print)
        slots = await open_slots(LIMITS)
        with freeze_repo(root) as repo:
            async with slots.sandbox(base) as sandbox:
                await sandbox.copy_in(repo.tar())
                session = ShellSession(sandbox)
                await session.prepare_repo()
                assert (await session.run(setup, timeout_seconds=60)).exit_code == 0
                saved = prepared_image(
                    sandbox, investigation_id="test-1", snapshot_sha256=repo.sha256, lifetime_seconds=300
                )
                image = await saved.__aenter__()
            try:
                await act(image, slots)
            finally:
                await saved.__aexit__(None, None, None)

    asyncio.run(main())


async def output(session: ShellSession, command: str) -> str:
    return (await session.run(command, timeout_seconds=60)).output.strip()


def test_experiments_start_equal_and_cannot_see_each_other(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FAKE_API_KEY", "host-only-value")
    root = make_repo(tmp_path, {"app/value.txt": "original"})

    async def act(image: PreparedImage, slots: SandboxSlots) -> None:
        both_wrote = asyncio.Barrier(2)

        async def experiment(name: str) -> str:
            async with slots.sandbox(image.image_id) as sandbox:
                assert inspect(sandbox.name)["HostConfig"]["Memory"] == slots.plan.memory_mb * 1024 * 1024
                session = ShellSession(sandbox)
                start = await output(session, 'echo "$PWD $TOOL $(cat value.txt)"; ls /tmp/mine 2>&1')
                assert start.startswith("/work/repo/app installed original"), start
                assert "No such file" in start
                await session.run(f"echo {name} | tee value.txt > /tmp/mine", timeout_seconds=60)
                await both_wrote.wait()
                return await output(session, "cat value.txt /tmp/mine")

        assert slots.plan.slots == 2
        results = await asyncio.gather(experiment("one"), experiment("two"))
        assert list(results) == ["one\none", "two\ntwo"]

        labels = inspect(image.name)["Config"]["Labels"]
        assert labels["dev.newcomer.investigation"] == "test-1"
        assert labels["dev.newcomer.snapshot"] == image.snapshot_sha256
        assert "host-only-value" not in json.dumps(inspect(image.name))

    with_prepared(root, "cd app && export TOOL=installed", act)


def test_a_third_experiment_waits_for_a_free_slot(tmp_path: Path) -> None:
    async def act(image: PreparedImage, slots: SandboxSlots) -> None:
        most = 0

        async def experiment() -> None:
            nonlocal most
            async with slots.sandbox(image.image_id) as sandbox:
                await sandbox.exec("sleep 1", timeout_seconds=30)
                running = docker("ps", "--quiet", "--filter", f"ancestor={image.image_id}").split()
                most = max(most, len(running))

        await asyncio.gather(*(experiment() for _ in range(4)))
        assert most == 2

    with_prepared(make_repo(tmp_path, {"a": "1"}), "true", act)


def test_when_one_experiment_breaks_the_other_is_stopped_and_all_is_removed(tmp_path: Path) -> None:
    async def act(image: PreparedImage, slots: SandboxSlots) -> None:
        async def hang() -> None:
            async with slots.sandbox(image.image_id) as sandbox:
                await sandbox.exec("sleep 600", timeout_seconds=600)

        async def break_down() -> None:
            async with slots.sandbox(image.image_id):
                await asyncio.sleep(1)
                raise RuntimeError("infrastructure")

        async with asyncio.TaskGroup() as group:
            group.create_task(hang())
            group.create_task(break_down())

    with pytest.raises(ExceptionGroup) as failure:
        with_prepared(make_repo(tmp_path, {"a": "1"}), "true", act)
    assert [str(error) for error in failure.value.exceptions] == ["infrastructure"]


@pytest.mark.parametrize("delay", [0.05, 0.3, 1.0, 3.0])
def test_a_cancel_at_any_point_leaves_no_image_behind(delay: float) -> None:
    async def work(ready: asyncio.Event) -> None:
        sandbox = await create_sandbox(await ensure_image(print), LIMITS)
        try:
            await sandbox.exec("head -c 50M /dev/urandom > /work/big", timeout_seconds=30)
            ready.set()
            async with prepared_image(
                sandbox, investigation_id="x", snapshot_sha256="x", lifetime_seconds=300
            ):
                await asyncio.sleep(600)
        finally:
            await sandbox.dispose()

    async def main() -> None:
        ready = asyncio.Event()
        task = asyncio.create_task(work(ready))
        await ready.wait()
        await asyncio.sleep(delay)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(main())


def test_expired_images_are_removed_but_never_live_ones(tmp_path: Path) -> None:
    async def main() -> None:
        base = await ensure_image(print)
        name = "newcomer-prepared:test-leftover"
        expired = ["--change=LABEL dev.newcomer.prepared=1", "--change=LABEL dev.newcomer.expires=1"]
        sandbox = await create_sandbox(base, LIMITS)
        user = "newcomer-test-user"
        try:
            docker("commit", *expired, sandbox.name, name)
            async with prepared_image(
                sandbox, investigation_id="x", snapshot_sha256="x", lifetime_seconds=300
            ) as live:
                docker(
                    "run",
                    "--detach",
                    "--name",
                    user,
                    "--label",
                    "dev.newcomer.expires=",
                    name,
                    "sleep",
                    "600",
                )
                assert await remove_expired_images() == [], "still used by a container"
                docker("rm", "--force", user)
                assert await remove_leftovers() == [f"image {name}"]
                assert inspect(live.name)["Id"] == live.image_id
        finally:
            await sandbox.dispose()
            for arguments in (("rm", "--force", user), ("image", "rm", name)):
                docker_quietly(*arguments)

    asyncio.run(main())


def docker_quietly(*arguments: str) -> None:
    try:
        docker(*arguments)
    except Exception as error:
        assert re.search("returned non-zero exit status", str(error))


def test_ids_cannot_smuggle_in_other_image_settings() -> None:
    async def main() -> None:
        sandbox = await create_sandbox(await ensure_image(print), LIMITS)
        try:
            with pytest.raises(ValueError, match="not a valid id"):
                async with prepared_image(
                    sandbox, investigation_id="x y=1", snapshot_sha256="x", lifetime_seconds=300
                ):
                    pass
        finally:
            await sandbox.dispose()

    asyncio.run(main())
