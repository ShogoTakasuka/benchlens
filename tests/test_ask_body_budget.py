"""Verify ask admission and reservation cleanup without opening sockets."""

import asyncio
from contextlib import ExitStack, suppress
import json

import pytest
from starlette.requests import Request

import llm_registry as registry
import main
import request_limits
from test_llm import answer
from test_llm_slots import EMPTY, USER, streamed_request, wait_until


ASK = "/api/llm/ask"
BODY = b'{"question":"q"}'
BUSY = "commands_busy"


def assert_counts(*, users=0, total=0, received=0):
    counts = registry.gate_counts()
    assert counts["ask"]["held"] == users
    assert counts["ask_total"] == {**EMPTY, "held": total}
    assert counts["ask_bytes"] == received
    if not users:
        assert counts["ask"] == EMPTY


def body_chunk(body, *, more=True):
    return {"type": "http.request", "body": body, "more_body": more}


def run_stream(client, receive):
    return asyncio.run(asyncio.wait_for(streamed_request(client, ASK, receive), 5))


def test_body_budget_refuses_the_chunk_that_would_exceed_it(logged_in, monkeypatch):
    monkeypatch.setattr(registry, "_ask_bytes", request_limits.ByteBudget(8))
    chunks = iter([b"12345", b"6789"])

    async def receive():
        chunk = next(chunks, None)
        if chunk is None:
            await asyncio.Future()
        assert_counts(users=1, received=0 if chunk == b"12345" else 5)
        return body_chunk(chunk)

    status, payload = run_stream(logged_in, receive)
    assert status == 429
    assert json.loads(payload)["code"] == BUSY
    assert list(chunks) == []
    assert_counts()


def test_content_length_does_not_reserve_bytes(logged_in, monkeypatch):
    monkeypatch.setattr(registry, "_ask_bytes", request_limits.ByteBudget(8))
    real_stream = Request.stream
    seen = []

    async def stream(request):
        if request.url.path == ASK:
            assert request.headers["content-length"] == "65536"
            assert_counts(users=1)
            seen.append(True)
        async for chunk in real_stream(request):
            yield chunk

    monkeypatch.setattr(Request, "stream", stream)
    reply = logged_in.post(ASK, content=b"", headers={"content-length": "65536"})
    assert reply.status_code == 422, reply.text
    assert seen == [True]
    assert_counts()


async def fill_total(slots):
    for number in range(16):
        slot = await registry.take_ask_slot(f"{number // 4:032x}")
        slots.callback(slot.release)
        await slot.take_total()


def test_full_total_rejects_before_reading(logged_in, monkeypatch):
    def fail_to_read(request):
        pytest.fail("A request tried to read its body while the total was full")

    monkeypatch.setattr(Request, "stream", fail_to_read)

    async def receive():
        await asyncio.Future()

    async def run():
        with ExitStack() as slots:
            await fill_total(slots)
            status, payload = await streamed_request(logged_in, ASK, receive)
            assert status == 429 and json.loads(payload)["code"] == BUSY
            assert_counts(users=16, total=16)
        assert_counts()

    asyncio.run(asyncio.wait_for(run(), 5))


def test_total_fills_during_upload(logged_in):
    async def run():
        with ExitStack() as slots:
            chunks = iter([b"{", b"x"])

            async def receive():
                chunk = next(chunks, None)
                if chunk is None:
                    await asyncio.Future()
                if chunk == b"{":
                    assert_counts(users=1)
                    return body_chunk(chunk)
                assert_counts(users=1, received=1)
                await fill_total(slots)
                assert_counts(users=17, total=16, received=1)
                return body_chunk(chunk, more=False)

            status, payload = await streamed_request(logged_in, ASK, receive)
            assert status == 429 and json.loads(payload)["code"] == BUSY
            assert_counts(users=16, total=16)
        assert_counts()

    asyncio.run(asyncio.wait_for(run(), 5))


@pytest.mark.parametrize(("payload", "expected"), [
    ({"question": "q"}, 200),
    ({"question": "q", "images": ["!"]}, 400),
    ({"images": 5}, 422),
])
def test_completed_body_releases_all_reservations(logged_in, configure_llm, payload, expected):
    configure_llm(openers={"ollama": lambda *args, **kwargs: answer()})
    reply = logged_in.post(ASK, json=payload)
    assert reply.status_code == expected, reply.text
    assert_counts()


@pytest.mark.parametrize(("outcome", "expected"), [("disconnect", 400), ("timeout", 408), ("oversize", 413)])
def test_interrupted_body_releases_all_reservations(logged_in, monkeypatch, outcome, expected):
    monkeypatch.setattr(request_limits, "LLM_BODY_SECONDS", 0.1)
    monkeypatch.setattr(request_limits, "LLM_BODY_LIMIT", 8)
    tail = iter([{"type": "http.disconnect"} if outcome == "disconnect" else body_chunk(b"x" * 8)])
    first = True

    async def receive():
        nonlocal first
        if first:
            first = False
            assert_counts(users=1)
            return body_chunk(b"{")
        if outcome == "timeout":
            await asyncio.Future()
        message = next(tail, None)
        if message is None:
            await asyncio.Future()
        assert_counts(users=1, received=1)
        return message

    status, _ = run_stream(logged_in, receive)
    assert status == expected
    assert_counts()


def test_disconnected_request_keeps_reservations_until_work_ends(logged_in, monkeypatch):
    async def run():
        started = asyncio.Event()
        finish = asyncio.Event()
        disconnected = asyncio.Event()
        chunks = iter([body_chunk(BODY, more=False)])

        async def receive():
            chunk = next(chunks, None)
            if chunk is not None:
                return chunk
            await disconnected.wait()
            return {"type": "http.disconnect"}

        async def work(*args):
            started.set()
            await finish.wait()
            return "ok", {}

        monkeypatch.setattr(registry, "_chat", work)
        task = asyncio.create_task(streamed_request(logged_in, ASK, receive))
        try:
            await asyncio.wait_for(started.wait(), 3)
            assert_counts(users=1, total=1, received=len(BODY))
            disconnected.set()
            # Simulate the server cancelling the ASGI task on disconnect.
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            assert_counts(users=1, total=1, received=len(BODY))
        finally:
            finish.set()
            with suppress(asyncio.CancelledError):
                await task
        await wait_until(lambda: registry.gate_counts()["ask"]["held"] == 0)
        assert_counts()

    asyncio.run(asyncio.wait_for(run(), 5))


def test_byte_budget():
    budget = request_limits.ByteBudget(5)
    assert budget.limit == 5 and budget.used == 0
    assert budget.try_add(5)
    assert not budget.try_add(1)
    assert budget.used == 5
    budget.sub(3)
    assert budget.try_add(3)
    budget.sub(5)
    assert budget.used == 0


def test_ask_slot_release_is_idempotent_across_threads():
    async def run():
        slot = await registry.take_ask_slot(USER)
        try:
            assert not slot.handed_over
            assert slot.add_bytes(3)
            assert_counts(users=1, received=3)
            await slot.take_total()
            assert_counts(users=1, total=1, received=3)
            await asyncio.gather(asyncio.to_thread(slot.release), asyncio.to_thread(slot.release))
        finally:
            slot.release()
        assert_counts()

    asyncio.run(run())
