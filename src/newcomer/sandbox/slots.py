"""Decides how many containers may run at once, and never lets more than that run."""

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace

from newcomer.sandbox.container import (
    DEFAULT_MEMORY_SHARE,
    MAX_DEFAULT_MEMORY_MB,
    DockerSandbox,
    create_sandbox,
    docker_memory,
    fit_memory,
)
from newcomer.sandbox.types import SandboxLimits

DEFAULT_SLOTS = 2
MIN_SLOT_MEMORY_MB = 1024
"""With less than this, installing packages often fails. Fewer containers are better then."""


@dataclass(frozen=True)
class SlotPlan:
    slots: int
    memory_mb: int
    """For each container."""


def plan_slots(wanted: int, requested_mb: int | None, docker_total_bytes: int) -> SlotPlan:
    """Uses fewer slots than wanted if the containers would not fit together.

    Several containers together never get more than one container gets by default.
    A single one may still get up to everything Docker has, if that was asked for.
    """
    if wanted < 1:
        raise ValueError("at least one slot is needed")
    alone = fit_memory(requested_mb, docker_total_bytes)
    shared_mb = int(docker_total_bytes // (1024 * 1024) * DEFAULT_MEMORY_SHARE)
    for slots in range(wanted, 1, -1):
        each = requested_mb or min(MAX_DEFAULT_MEMORY_MB, shared_mb // slots)
        if each * slots <= shared_mb and (requested_mb or each >= MIN_SLOT_MEMORY_MB):
            return SlotPlan(slots, each)
    return SlotPlan(1, alone)


class SandboxSlots:
    """Hands out containers. Whoever asks when all slots are taken waits for a free one.

    The limit holds within this process only.
    """

    def __init__(self, plan: SlotPlan, limits: SandboxLimits) -> None:
        self.plan = plan
        self.limits = replace(limits, memory_mb=plan.memory_mb)
        self._free = asyncio.Semaphore(plan.slots)

    @asynccontextmanager
    async def sandbox(
        self, image: str, *, on_slot: Callable[[], None] = lambda: None
    ) -> AsyncIterator[DockerSandbox]:
        """A new container, removed at the end. Its slot is free only once it is really gone.

        `on_slot` is called when the wait for a slot is over, before the container starts.
        """
        async with self._free:
            on_slot()
            sandbox = await create_sandbox(image, self.limits)
            try:
                yield sandbox
            finally:
                await sandbox.dispose()


async def open_slots(limits: SandboxLimits, wanted: int = DEFAULT_SLOTS) -> SandboxSlots:
    return SandboxSlots(plan_slots(wanted, limits.memory_mb, await docker_memory()), limits)
