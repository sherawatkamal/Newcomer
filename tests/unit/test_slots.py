import asyncio

import pytest

from newcomer.errors import UserError
from newcomer.sandbox import slots
from newcomer.sandbox.slots import SandboxSlots, SlotPlan, plan_slots
from newcomer.sandbox.types import SandboxLimits

MB = 1024**2
GB = 1024**3


@pytest.mark.parametrize(
    ("wanted", "requested_mb", "docker_bytes", "plan"),
    [
        (1, None, 4 * GB, SlotPlan(1, 2662)),  # the same as fit_memory: README mode is unchanged
        (2, None, 4 * GB, SlotPlan(2, 1331)),
        (2, None, 32 * GB, SlotPlan(2, 4096)),
        (2, None, 2 * GB, SlotPlan(1, 1331)),  # two would get too little each
        (3, None, 4 * GB, SlotPlan(2, 1331)),
        (2, 1300, 4 * GB, SlotPlan(2, 1300)),
        (2, 2000, 4 * GB, SlotPlan(1, 2000)),  # needs more memory, so it runs alone
        (2, 4096, 4 * GB, SlotPlan(1, 4096)),
        (2, 512, 2 * GB, SlotPlan(2, 512)),  # little, but asked for
    ],
)
def test_containers_share_the_memory_or_run_alone(
    wanted: int, requested_mb: int | None, docker_bytes: int, plan: SlotPlan
) -> None:
    assert plan_slots(wanted, requested_mb, docker_bytes) == plan
    if plan.slots > 1:
        assert plan.slots * plan.memory_mb * MB <= docker_bytes * 0.65


def test_impossible_plans_are_refused() -> None:
    with pytest.raises(UserError, match="more than the 4096 MB Docker has"):
        plan_slots(2, 5000, 4 * GB)
    with pytest.raises(ValueError, match="at least one"):
        plan_slots(0, None, 4 * GB)


class FakeSandbox:
    running = 0
    most = 0

    def __init__(self) -> None:
        FakeSandbox.running += 1
        FakeSandbox.most = max(FakeSandbox.most, FakeSandbox.running)

    async def dispose(self) -> None:
        await asyncio.sleep(0.01)  # a slot must stay taken until the container is gone
        FakeSandbox.running -= 1


@pytest.fixture
def created(monkeypatch: pytest.MonkeyPatch) -> list[int | None]:
    FakeSandbox.running = FakeSandbox.most = 0
    memory: list[int | None] = []

    async def create(image: str, limits: SandboxLimits) -> FakeSandbox:
        memory.append(limits.memory_mb)
        if image == "broken":
            raise RuntimeError("docker run failed")
        return FakeSandbox()

    monkeypatch.setattr(slots, "create_sandbox", create)
    return memory


@pytest.mark.parametrize("count", [1, 2])
def test_never_more_containers_than_slots(created: list[int | None], count: int) -> None:
    async def main() -> None:
        pool = SandboxSlots(SlotPlan(count, 1000), SandboxLimits())

        async def work() -> None:
            async with pool.sandbox("image"):
                await asyncio.sleep(0.01)

        await asyncio.gather(*(work() for _ in range(6)))

    asyncio.run(main())
    assert (FakeSandbox.most, FakeSandbox.running) == (count, 0)
    assert created == [1000] * 6


def test_a_slot_is_free_again_after_a_failure_or_a_cancel(created: list[int | None]) -> None:
    async def main() -> None:
        pool = SandboxSlots(SlotPlan(1, 1000), SandboxLimits())
        with pytest.raises(RuntimeError, match="docker run failed"):
            async with pool.sandbox("broken"):
                pass
        with pytest.raises(ValueError, match="experiment"):
            async with pool.sandbox("image"):
                raise ValueError("experiment")

        async def hang() -> None:
            async with pool.sandbox("image"):
                await asyncio.sleep(60)

        task = asyncio.create_task(hang())
        await asyncio.sleep(0.01)
        assert FakeSandbox.running == 1
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        async with asyncio.timeout(1), pool.sandbox("image"):
            assert FakeSandbox.running == 1

    asyncio.run(main())
    assert FakeSandbox.running == 0
