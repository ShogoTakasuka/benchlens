"""Exercise LLM admission and the lifetime of the work it admits."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import threading
import time
from types import SimpleNamespace

import pytest
from starlette.requests import Request

import llm_registry as registry
import main
import request_limits
from llm_mouths import codes
from conftest import OLLAMA_MOUTH
from test_llm import WORK, answer

USER = "a" * 32
OTHER = "b" * 32
EMPTY = {"held": 0, "waiting": 0, "users": 0}


async def wait_until(predicate):
    async with asyncio.timeout(5):
        while not predicate():
            await asyncio.sleep(0.001)


async def streamed_request(client, path, receive, *, authenticated=True):
    request = client.build_request("POST", path, headers={
        "content-type": "application/json", "transfer-encoding": "chunked",
    })
    headers = [(key.lower(), value) for key, value in request.headers.raw
               if key.lower() != b"content-length" and (authenticated or key.lower() != b"cookie")]
    scope = {
        "type": "http", "method": "POST", "scheme": "https", "path": path,
        "root_path": "", "query_string": b"", "headers": headers,
        "http_version": "1.1", "client": ("testclient", 50000),
        "server": ("testserver", 443),
    }
    messages = []

    async def send(message):
        messages.append(message)

    await main.app(scope, receive, send)
    return messages[0]["status"], b"".join(message.get("body", b"") for message in messages)


def test_ask_caps_and_rejects_before_reading(logged_in, monkeypatch, caplog):
    async def receive():
        # ASGI's response middleware can listen for disconnect after rejection.
        # A client that is still uploading has no complete body to deliver.
        await asyncio.Future()

    def read_body(request):
        pytest.fail("The rejected request started reading its body")

    real_user = main._llm_user
    public_id = USER

    async def authenticated_user(request):
        await real_user(request)
        return SimpleNamespace(public_id=public_id)

    monkeypatch.setattr(main, "_llm_user", authenticated_user)
    monkeypatch.setattr(Request, "stream", read_body)
    monkeypatch.setattr(request_limits, "_limit_counts", {})

    async def run():
        nonlocal public_id
        status, _ = await streamed_request(logged_in, WORK[0][0], receive, authenticated=False)
        assert status == 401
        with ExitStack() as slots:
            for _ in range(4):
                slot = await registry.take_ask_slot(USER)
                slots.callback(slot.release)
                await slot.take_total()
            status, body = await streamed_request(logged_in, WORK[1][0], receive)
            assert status == 429 and b'"code":"commands_busy"' in body
            assert registry.gate_counts()["ask"] == {"held": 4, "waiting": 0, "users": 1}
            for number in range(3):
                for _ in range(4):
                    slot = await registry.take_ask_slot(f"{number:032x}")
                    slots.callback(slot.release)
                    await slot.take_total()
            assert registry.gate_counts()["ask"] == {"held": 16, "waiting": 0, "users": 4}
            assert registry.gate_counts()["ask_total"]["held"] == 16
            public_id = OTHER
            status, body = await streamed_request(logged_in, WORK[0][0], receive)
            assert status == 429 and b'"code":"commands_busy"' in body
            assert registry.gate_counts()["ask"]["users"] == 4
        assert registry.gate_counts()["ask"] == EMPTY

    asyncio.run(asyncio.wait_for(run(), 5))
    hits = [record.message for record in caplog.records if "name=ask_busy" in record.message]
    assert hits == [f"limit hit: name=ask_busy count=1 user={USER[:8]}"]


@pytest.mark.parametrize("outcome", ["timeout", "disconnect", "oversize"])
def test_incomplete_ask_body_returns_slot(logged_in, monkeypatch, caplog, outcome):
    monkeypatch.setattr(request_limits, "_limit_counts", {})
    monkeypatch.setattr(request_limits, "LLM_BODY_SECONDS", 0.05)
    monkeypatch.setattr(request_limits, "LLM_BODY_LIMIT", 16)
    chunks = 0

    async def receive():
        nonlocal chunks
        if chunks == 2:
            await asyncio.Future()
        chunks += 1
        assert registry.gate_counts()["ask"]["held"] == 1
        if chunks == 1:
            return {"type": "http.request", "body": b"{", "more_body": True}
        if outcome == "timeout":
            await asyncio.Future()
        if outcome == "disconnect":
            return {"type": "http.disconnect"}
        return {"type": "http.request", "body": b"x" * 16, "more_body": False}

    status, body = asyncio.run(streamed_request(logged_in, WORK[0][0], receive))
    assert chunks == 2
    expected = {"timeout": (408, b"timeout"), "disconnect": (400, b"error parsing"),
                "oversize": (413, b"context_too_large")}
    expected_status, detail = expected[outcome]
    assert status == expected_status and detail in body
    assert registry.gate_counts()["ask"] == EMPTY
    if outcome == "timeout":
        assert "name=llm_body_timeout" in caplog.text


@pytest.mark.parametrize("path,payload", WORK)
def test_ask_routes_return_slots_on_success_and_errors(logged_in, configure_llm, path, payload):
    configure_llm(openers={"ollama": lambda *args, **kwargs: answer("{}")})
    assert logged_in.post(path, json=payload).status_code == 200
    assert registry.gate_counts()["ask"] == EMPTY
    response = logged_in.post(path, json={**payload, "images": ["!"]})
    assert response.status_code == 400 and response.json()["code"] == codes.IMAGE_TYPE_UNSUPPORTED
    assert registry.gate_counts()["ask"] == EMPTY
    assert logged_in.post(path, json={"images": 5}).status_code == 422
    assert registry.gate_counts()["ask"] == EMPTY


@pytest.mark.parametrize("retire", [False, True], ids=["disconnect", "account-retired"])
def test_ask_slot_follows_work_after_handoff(monkeypatch, retire):
    async def run():
        started = asyncio.Event()
        finish = asyncio.Event()
        cancels = []

        async def fake_chat(*args):
            cancels.append(args[-1])
            started.set()
            await finish.wait()
            return "ok"

        monkeypatch.setattr(registry, "_chat", fake_chat)
        slot = await registry.take_ask_slot(USER)
        task = asyncio.create_task(registry.chat(
            None, USER, "q", [], lang="en", models_selected={}, slot=slot,
        ))
        await asyncio.wait_for(started.wait(), 5)
        assert slot.handed_over
        if retire:
            registry.begin_user_deletion(USER)
        try:
            if retire:
                drain = asyncio.get_running_loop().run_in_executor(
                    None, lambda: registry.drain_user(USER, cancel_requests=True),
                )
                await wait_until(cancels[0].is_set)
                new_slot = await registry.take_ask_slot(USER)
                try:
                    with pytest.raises(registry.LLMError, match=registry.ACCOUNT_DELETING):
                        await registry.chat(None, USER, "q", [], lang="en", models_selected={}, slot=new_slot)
                    assert not new_slot.handed_over
                finally:
                    new_slot.release()
                assert not drain.done()
            else:
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task
            assert cancels[0].is_set()
            assert registry.gate_counts()["ask"]["held"] == 1
        finally:
            finish.set()
            if retire:
                registry.end_user_deletion(USER)
        if retire:
            assert await asyncio.wait_for(drain, 5)
            assert await task == "ok"
        await wait_until(lambda: registry.gate_counts()["ask"] == EMPTY)

    asyncio.run(run())


def test_status_queue_and_ask_isolation(logged_in, configure_llm, monkeypatch, caplog):
    configured = configure_llm(openers={"ollama": lambda *args, **kwargs: answer()})
    monkeypatch.setattr(request_limits, "_limit_counts", {})
    real_choices = configured.choices
    unblock = threading.Event()

    def choices(*, user, notices):
        if user == USER:
            assert unblock.wait(8)
        return real_choices(user=user, notices=notices)

    monkeypatch.setattr(configured, "choices", choices)
    monkeypatch.setattr(registry.login, "state", lambda *args, **kwargs: {"exists": False, "status": "logged_out"})
    bounded_calls = []
    bounded = registry._bounded_login_call

    async def track_timeout(work):
        bounded_calls.append(True)
        return await bounded(work)

    monkeypatch.setattr(registry, "_bounded_login_call", track_timeout)
    real_user = main._llm_user

    async def authenticated_user(request):
        await real_user(request)
        return SimpleNamespace(public_id=USER)

    monkeypatch.setattr(main, "_llm_user", authenticated_user)

    async def run():
        first = [asyncio.create_task(registry.choices(USER)) for _ in range(2)]
        login_status = asyncio.create_task(registry.login_state(USER, "ollama"))
        queued = [asyncio.create_task(registry.choices(USER)) for _ in range(31)]
        try:
            await wait_until(lambda: registry.gate_counts()["status"]["waiting"] == 32)
            assert registry.gate_counts()["status"] == {"held": 2, "waiting": 32, "users": 1}
            assert bounded_calls == []
            response = await asyncio.wait_for(asyncio.to_thread(logged_in.get, "/api/llm/choices"), 2)
            assert response.status_code == 429 and response.json()["code"] == codes.COMMANDS_BUSY
            assert await asyncio.wait_for(registry.choices(OTHER), 2)
            result, _ = await asyncio.wait_for(
                registry.chat(None, USER, "q", [], lang="en", models_selected={}), 2,
            )
            assert result == "ok"
            queued[-1].cancel()
            with pytest.raises(asyncio.CancelledError):
                await queued.pop()
            assert registry.gate_counts()["status"]["waiting"] == 31
        finally:
            unblock.set()
        await asyncio.wait_for(asyncio.gather(*first, login_status, *queued), 5)
        assert bounded_calls == [True]
        assert registry.gate_counts()["status"] == EMPTY

    asyncio.run(run())
    assert f"name=status_busy count=1 user={USER[:8]}" in caplog.text


def test_login_state_timeout_keeps_slot_until_worker_finishes(monkeypatch):
    started = threading.Event()
    finish = threading.Event()

    def state(*args, **kwargs):
        started.set()
        assert finish.wait(5)
        return {"exists": False, "status": "logged_out"}

    monkeypatch.setattr(registry.login, "state", state)
    monkeypatch.setattr(registry, "LOGIN_HTTP_TIMEOUT_SECONDS", 0.1)

    async def run():
        try:
            with pytest.raises(registry.LLMError, match=codes.LOGIN_TIMEOUT):
                await registry.login_state(USER, "ollama")
            assert started.is_set()
            assert registry.gate_counts()["status"]["held"] == 1
        finally:
            finish.set()
        await wait_until(lambda: registry.gate_counts()["status"] == EMPTY)

    asyncio.run(run())


@pytest.fixture
def login_mouths(configure_llm, monkeypatch):
    mouths = [{**OLLAMA_MOUTH, "id": f"mouth-{number}"} for number in range(5)]
    configured = configure_llm(mouths, default="mouth-0", openers={
        "mouth-0": lambda *args, **kwargs: answer(),
    })

    def start(config, user, mouth):
        assert threading.current_thread().name.startswith("llm-start")
        return SimpleNamespace(handle=object(), url="https://login.example", code=None)

    def cancel(handle):
        assert threading.current_thread().name.startswith("llm-status")

    monkeypatch.setattr(registry.login, "start", start)
    monkeypatch.setattr(registry.login, "cancel", cancel)
    monkeypatch.setattr(registry.login, "cancel_all", lambda: None)
    yield configured
    asyncio.run(registry.cancel_all_logins())


def test_llm_executors_run_with_default_pool_full(login_mouths, monkeypatch):
    configured = login_mouths

    def on_pool(fn, name):
        def check(*args, **kwargs):
            assert threading.current_thread().name.startswith(name)
            return fn(*args, **kwargs)
        return check

    monkeypatch.setattr(configured, "request_choice", on_pool(configured.request_choice, "llm-ask"))
    monkeypatch.setattr(registry, "_decode_images", on_pool(registry._decode_images, "llm-ask"))
    monkeypatch.setattr(configured, "choices", on_pool(configured.choices, "llm-status"))
    monkeypatch.setattr(registry.login, "state", on_pool(
        lambda *args, **kwargs: {"exists": False, "status": "logged_out"}, "llm-status",
    ))
    monkeypatch.setattr(registry, "_start_finished", on_pool(registry._start_finished, "llm-start"))

    async def refused(user):
        raise registry.LLMError(codes.LOGIN_FAILED)

    async def work():
        assert await registry.choices(USER)
        assert (await registry.login_state(USER, "mouth-0"))["status"] == "logged_out"
        with pytest.raises(registry.LLMError, match=codes.LOGIN_FAILED):
            await registry.login_start(USER, "mouth-0", verify_user=refused)
        pending = await registry.login_start(USER, "mouth-0")
        await registry.cancel_login(USER, pending["handle"])
        result, _ = await registry.chat(None, USER, "q", [], lang="en", models_selected={})
        assert result == "ok"

    async def run():
        loop = asyncio.get_running_loop()
        loop.set_default_executor(ThreadPoolExecutor(1))
        started = threading.Event()
        release = threading.Event()

        def hold():
            started.set()
            release.wait()

        occupant = loop.run_in_executor(None, hold)
        try:
            await wait_until(started.is_set)
            await asyncio.wait_for(work(), 3)
            assert not occupant.done()
        finally:
            release.set()
            await occupant

    asyncio.run(run())


def test_login_start_per_user_and_duplicate_http(logged_in, login_mouths, monkeypatch, caplog):
    monkeypatch.setattr(request_limits, "_limit_counts", {})

    def start(number):
        return logged_in.post("/api/llm/login/start", json={"mouth_id": f"mouth-{number}"})

    tokens = []
    for number in range(4):
        response = start(number)
        assert response.status_code == 200
        tokens.append(response.json()["handle"])
    duplicate = start(0)
    assert duplicate.status_code == 409 and duplicate.json()["code"] == codes.LOGIN_IN_PROGRESS
    full = start(4)
    assert full.status_code == 429 and full.json()["code"] == registry.LOGIN_BUSY
    assert "name=login_start_busy" in caplog.text
    with registry._login_lock:
        registry._login_tokens[tokens[0]].deadline = time.monotonic() - 1
    assert start(0).status_code == 200


def test_login_start_total_and_starting_markers(login_mouths):
    async def run():
        release = asyncio.Event()

        async def verify_user(user):
            await release.wait()

        async def check(user, mouth, code):
            with pytest.raises(registry.LLMError, match=code):
                await registry.login_start(user, mouth)

        tasks = [asyncio.create_task(registry.login_start(
            f"{number // 4:032x}", f"mouth-{number % 4}", verify_user=verify_user,
        )) for number in range(32)]
        try:
            await wait_until(lambda: sum(map(len, registry._starting.values())) == 32)
            await check("0" * 32, "mouth-0", codes.LOGIN_IN_PROGRESS)
            await check("0" * 32, "mouth-4", registry.LOGIN_BUSY)
            await check(OTHER, "mouth-0", registry.LOGIN_BUSY)
        finally:
            release.set()
        tokens = await asyncio.wait_for(asyncio.gather(*tasks), 5)
        assert not registry._starting
        await check(OTHER, "mouth-0", registry.LOGIN_BUSY)
        await registry.cancel_login("0" * 32, tokens[0]["handle"])
        assert await registry.login_start(OTHER, "mouth-0")

    asyncio.run(run())


def test_login_start_releases_after_failure_completion_and_disconnect(login_mouths, monkeypatch):
    start = registry.login.start
    cancel = registry.login.cancel

    async def run():
        async def refused(user):
            raise registry.LLMError(codes.LOGIN_FAILED)

        with pytest.raises(registry.LLMError, match=codes.LOGIN_FAILED):
            await registry.login_start(USER, "mouth-0", verify_user=refused)
        assert USER not in registry._starting

        def failed_start(*args):
            raise registry.LLMError(codes.LOGIN_FAILED)

        monkeypatch.setattr(registry.login, "start", failed_start)
        with pytest.raises(registry.LLMError, match=codes.LOGIN_FAILED):
            await registry.login_start(USER, "mouth-0")
        assert USER not in registry._starting
        monkeypatch.setattr(registry.login, "start", start)

        token = (await registry.login_start(USER, "mouth-0"))["handle"]
        monkeypatch.setattr(registry.login, "poll", lambda *args, **kwargs: {
            "status": "logged_in", "exists": True,
        })
        registry.login_begin_finish(USER, token, None, record_login=lambda *_: None)
        result = await registry.login_progress(USER, token, record_login=lambda *_: None)
        assert result["state"] == "logged_in"
        assert token not in registry._login_tokens

        started = threading.Event()
        release = threading.Event()
        cancelled = threading.Event()

        def slow_start(*args):
            started.set()
            assert release.wait(5)
            return start(*args)

        def discard(handle):
            cancel(handle)
            cancelled.set()

        monkeypatch.setattr(registry.login, "start", slow_start)
        monkeypatch.setattr(registry.login, "cancel", discard)
        task = asyncio.create_task(registry.login_start(USER, "mouth-0"))
        try:
            await wait_until(started.is_set)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            assert USER in registry._starting
        finally:
            release.set()
        await wait_until(lambda: cancelled.is_set() and not registry._login_tokens)
        assert await registry.login_start(USER, "mouth-0")

    asyncio.run(run())
