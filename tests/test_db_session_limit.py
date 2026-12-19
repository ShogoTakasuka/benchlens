import asyncio
import sqlite3
import threading
from contextlib import closing

import httpx
import pytest
from anyio.from_thread import start_blocking_portal
from sqlalchemy import text

import auth_router
import database
import llm_registry
import main
import request_limits as limits


PASSWORD = "secret123456"
BUSY = {
    "detail": "BenchLens is busy right now. Please wait a moment and try again.",
    "code": "db_busy",
    "args": {},
}


@pytest.fixture
def limit_one(monkeypatch):
    monkeypatch.setattr(limits, "DB_SESSION_CONCURRENCY", 1)
    monkeypatch.setattr(limits, "DB_SESSION_WAITERS", 1)
    monkeypatch.setattr(limits, "DB_SESSION_WAIT_SECONDS", 0.05)


@pytest.fixture
def manager(tmp_path, monkeypatch, limit_one):
    path = tmp_path / "limits.sqlite"
    monkeypatch.setattr(database, "DATABASE_PATH", path)
    return database.DatabaseManager(f"sqlite+aiosqlite:///{path}")


async def read_db(manager):
    async with manager.get_session() as db:
        return await db.scalar(text("SELECT count(*) FROM users"))


async def assert_busy(manager):
    with pytest.raises(limits.CodedHTTPError) as error:
        await read_db(manager)
    assert error.value.status_code == 503
    assert error.value.headers == {"Retry-After": "5"}
    assert error.value.limit_name == "db_busy"
    assert limits.error_body(error.value) == BUSY


def test_waiter_resumes_across_two_event_loops(manager, monkeypatch):
    init_db = manager.init_db
    initialization_loops = []

    async def initialize():
        assert not manager._session_limits
        initialization_loops.append(asyncio.get_running_loop())
        await init_db()

    monkeypatch.setattr(manager, "init_db", initialize)

    async def exercise():
        try:
            async with manager.get_session() as db:
                assert await db.scalar(text("SELECT count(*) FROM users")) == 0
                queued = asyncio.create_task(read_db(manager))
                await asyncio.sleep(0)
                assert not queued.done()
                await assert_busy(manager)
            assert await asyncio.wait_for(queued, 1) == 0
        finally:
            await manager.close()

    asyncio.run(exercise())
    asyncio.run(exercise())
    assert len(initialization_loops) == 1


def test_timeout_returns_waiter_and_exception_returns_slot(manager):
    async def exercise():
        try:
            with pytest.raises(ValueError):
                async with manager.get_session(write=True):
                    await assert_busy(manager)  # times out while the slot is held
                    queued = asyncio.create_task(read_db(manager))
                    await asyncio.sleep(0)
                    assert not queued.done()  # the timed-out waiter returned its place
                    raise ValueError
            assert await asyncio.wait_for(queued, 1) == 0
        finally:
            await manager.close()

    asyncio.run(exercise())


def test_cancellation_returns_waiter_and_slot_even_during_handoff(manager):
    async def exercise():
        try:
            async with manager.get_session():
                queued = asyncio.create_task(read_db(manager))
                await asyncio.sleep(0)
                queued.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await queued
                handoff = asyncio.create_task(read_db(manager))
                await asyncio.sleep(0)
                assert not handoff.done()
            # Release woke the waiter, but it has not yet resumed its acquire.
            handoff.cancel()
            with pytest.raises(asyncio.CancelledError):
                await handoff

            entered = asyncio.Event()

            async def hold():
                async with manager.get_session(write=True):
                    entered.set()
                    await asyncio.Future()

            active = asyncio.create_task(hold())
            await asyncio.wait_for(entered.wait(), 1)
            active.cancel()
            with pytest.raises(asyncio.CancelledError):
                await active
            assert await read_db(manager) == 0
        finally:
            await manager.close()

    asyncio.run(exercise())


@pytest.mark.parametrize("waiters", [0, 1], ids=["queue-full", "timeout"])
def test_me_returns_coded_503_with_fixture_client(client, limit_one, monkeypatch, waiters):
    monkeypatch.setattr(limits, "DB_SESSION_WAITERS", waiters)
    manager = auth_router.db_manager
    assert client.get("/api/auth/me").status_code == 401

    async def hold(*, task_status):
        async with manager.get_session():
            task_status.started()
            await asyncio.Future()

    with start_blocking_portal() as portal, monkeypatch.context() as patch:
        # Keep both the holder and the TestClient request on the same loop.
        patch.setattr(client, "portal", portal)
        holder, _ = portal.start_task(hold)
        try:
            response = client.get("/api/auth/me")
            assert response.status_code == 503
            assert response.headers["Retry-After"] == "5"
            assert response.json() == BUSY
        finally:
            holder.cancel()
    assert client.get("/api/auth/me").status_code == 401


@pytest.mark.parametrize("operation", ["login", "delete", "restore"])
def test_account_continuation_completes_while_db_is_busy(client, limit_one, monkeypatch, operation):
    # Keep the real authentication and DB operations. Only the cost of bcrypt
    # and the timing/result of external credential cleanup are substituted.
    crypto = auth_router.crypto_utils
    monkeypatch.setattr(crypto, "hash_password", lambda password: password)
    monkeypatch.setattr(crypto, "verify_password", lambda password, digest: password == digest)
    for username in ("owner", "member"):
        assert client.post("/api/auth/register", json={"username": username, "password": PASSWORD}).status_code == 200
    credentials = {"username": "member", "password": PASSWORD}
    if operation != "login":
        assert client.post("/api/auth/login", json=credentials).status_code == 200

    def db_row(query):
        with closing(sqlite3.connect(client.db_path)) as db:
            return db.execute(query).fetchone()

    async def exercise():
        ready = asyncio.Event()
        proceed = asyncio.Event()
        cleanup_proceed = threading.Event()
        loop = asyncio.get_running_loop()
        verify_login = auth_router._verify_gated_login

        async def pause_login(*args):
            verified = await verify_login(*args)
            ready.set()
            await proceed.wait()
            return verified

        def purge(_public_id):
            loop.call_soon_threadsafe(ready.set)
            assert cleanup_proceed.wait(3)
            if operation == "restore":
                raise OSError("test cleanup failure")

        monkeypatch.setattr(auth_router, "_verify_gated_login", pause_login)
        monkeypatch.setattr(llm_registry, "purge_user", purge)
        monkeypatch.setattr(limits, "DB_SESSION_WAIT_SECONDS", 3.0)
        manager = auth_router.db_manager

        async with httpx.AsyncClient(
            base_url="https://testserver", transport=httpx.ASGITransport(app=main.app),
            cookies=client.cookies,
        ) as browser:
            if operation == "login":
                request = browser.post("/api/auth/login", json=credentials)
            else:
                request = browser.request("DELETE", "/api/auth/me", json={"password": PASSWORD})
            async with asyncio.TaskGroup() as tasks:
                response_task = tasks.create_task(request)
                try:
                    await asyncio.wait_for(ready.wait(), 3)
                    if operation == "login":
                        assert db_row("SELECT count FROM login_failures") == (1,)
                    else:
                        assert db_row("SELECT status FROM users WHERE username='member'") == ("disabled",)

                    async with manager.get_session():
                        queued = tasks.create_task(read_db(manager))
                        await asyncio.sleep(0)
                        await assert_busy(manager)  # all normal waiting places are taken
                        monkeypatch.setattr(limits, "DB_SESSION_WAIT_SECONDS", 0.01)
                        proceed.set()
                        cleanup_proceed.set()
                        limiter = manager._session_limits[loop]
                        async with asyncio.timeout(1):
                            while limiter._waiting != 2:
                                assert not response_task.done()
                                await asyncio.sleep(0.001)
                        done, _ = await asyncio.wait([response_task], timeout=0.05)
                        assert not done  # still waiting past the ordinary timeout
                    await asyncio.wait_for(queued, 1)
                    response = await asyncio.wait_for(response_task, 1)
                finally:
                    cleanup_proceed.set()
            assert response.status_code == (500 if operation == "restore" else 200), response.text
            if operation == "login":
                assert db_row("SELECT count FROM login_failures") is None
                assert browser.cookies.get(auth_router.SESSION_COOKIE_NAME)
            else:
                expected = ("active",) if operation == "restore" else None
                assert db_row("SELECT status FROM users WHERE username='member'") == expected

    asyncio.run(exercise())
