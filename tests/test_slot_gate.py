import asyncio

import pytest

from request_limits import SlotFull, SlotGate


EMPTY = {"held": 0, "waiting": 0, "users": 0}


def test_first_eligible_waiter_gets_slot():
    async def scenario():
        gate = SlotGate(total=3, per_user=2)
        alice = [await gate.acquire("alice") for _ in range(2)]
        bob = await gate.acquire("bob")
        first = asyncio.create_task(gate.acquire("alice"))
        second = asyncio.create_task(gate.acquire("bob"))
        third = asyncio.create_task(gate.acquire("carol"))
        await asyncio.sleep(0)
        assert gate.counts() == {"held": 3, "waiting": 3, "users": 3}
        bob.release()
        bob = await second
        assert not first.done()
        assert not third.done()
        alice.pop().release()
        alice.append(await first)
        assert not third.done()
        bob.release()
        (await third).release()
        for token in alice:
            token.release()
        assert gate.counts() == EMPTY

    asyncio.run(asyncio.wait_for(scenario(), 2))


def test_waiting_cap_is_per_user():
    async def scenario():
        gate = SlotGate(total=1, max_waiting=1)
        holder = await gate.acquire("alice")
        alice = asyncio.create_task(gate.acquire("alice"))
        bob = asyncio.create_task(gate.acquire("bob"))
        await asyncio.sleep(0)
        for user in ("alice", "bob"):
            with pytest.raises(SlotFull):
                await gate.acquire(user)
        holder.release()
        (await alice).release()
        (await bob).release()
        assert gate.counts() == EMPTY

    asyncio.run(asyncio.wait_for(scenario(), 2))


def test_no_waiting_and_idempotent_release():
    async def scenario():
        gate = SlotGate(per_user=1, max_waiting=0)
        alice = await gate.acquire("alice")
        assert alice.handed_over is False
        alice.handed_over = True
        bob = await gate.acquire("bob")
        with pytest.raises(SlotFull):
            await gate.acquire("alice")
        alice.release()
        alice.release()
        assert gate.counts() == {"held": 1, "waiting": 0, "users": 1}
        bob.release()
        assert gate.counts() == EMPTY

    asyncio.run(scenario())


def test_wait_timeout_removes_waiter_and_user():
    async def scenario():
        gate = SlotGate(total=1, max_waiting=1)
        holder = await gate.acquire("alice")
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(gate.acquire("bob"), 0.02)
        assert gate.counts() == {"held": 1, "waiting": 0, "users": 1}
        holder.release()
        assert gate.counts() == EMPTY

    asyncio.run(scenario())


@pytest.mark.parametrize("deliver_before_cancel", [False, True])
def test_cancelling_granted_waiter_passes_slot_to_next(deliver_before_cancel):
    async def scenario():
        gate = SlotGate(total=1)
        holder = await gate.acquire("alice")
        first = asyncio.create_task(gate.acquire("bob"))
        second = asyncio.create_task(gate.acquire("carol"))
        await asyncio.sleep(0)
        holder.release()
        assert gate.counts() == {"held": 1, "waiting": 1, "users": 2}
        if deliver_before_cancel:
            await asyncio.sleep(0)
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
        (await second).release()
        assert gate.counts() == EMPTY

    asyncio.run(asyncio.wait_for(scenario(), 2))


def test_release_from_another_thread_and_loop():
    gate = SlotGate(total=1)
    holder = asyncio.run(gate.acquire("alice"))

    async def scenario():
        waiting = asyncio.create_task(gate.acquire("bob"))
        await asyncio.sleep(0)
        await asyncio.to_thread(holder.release)
        (await waiting).release()
        assert gate.counts() == EMPTY

    asyncio.run(asyncio.wait_for(scenario(), 2))


def test_release_skips_waiter_on_closed_loop():
    gate = SlotGate(total=1)
    holder = asyncio.run(gate.acquire("alice"))
    abandoned = gate.acquire("bob")

    async def start_waiting():
        # Suspend without creating a Task that asyncio.run cancels on exit.
        assert isinstance(abandoned.send(None), asyncio.Future)

    asyncio.run(start_waiting())
    try:
        async def scenario():
            waiting = asyncio.create_task(gate.acquire("carol"))
            await asyncio.sleep(0)
            assert gate.counts() == {"held": 1, "waiting": 2, "users": 3}
            holder.release()
            (await waiting).release()
            assert gate.counts() == EMPTY

        asyncio.run(asyncio.wait_for(scenario(), 2))
    finally:
        abandoned.close()
