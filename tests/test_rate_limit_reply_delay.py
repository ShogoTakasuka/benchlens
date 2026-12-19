import asyncio
import sqlite3
from contextlib import asynccontextmanager, closing
from datetime import datetime
from time import monotonic

import pytest

import auth_router
from test_login_lanes import assert_idle, async_browser, wait_for
from test_user_registration import assert_account_error, login, register


@pytest.fixture
def limited_login(client, monkeypatch):
    monkeypatch.setattr(auth_router, "LOGIN_FAILURE_LIMIT", 1)
    assert_account_error(login(client, "rate-limited", "wrong-password"), 401, "invalid_credentials")
    return {"username": "rate-limited", "password": "wrong-password"}


def test_429_reply_is_delayed_without_changing_body_or_retry_after(client, monkeypatch):
    # Fix the failure-window clock so Retry-After stays comparable across requests.
    now = datetime(2026, 1, 1)

    class FixedDatetime(datetime):
        @classmethod
        def utcnow(cls):
            return now

    monkeypatch.setattr(auth_router, "datetime", FixedDatetime)
    monkeypatch.setattr(auth_router, "LOGIN_FAILURE_LIMIT", 1)
    assert_account_error(login(client, "rate-limited", "wrong-password"), 401, "invalid_credentials")
    monkeypatch.setattr(auth_router, "RATE_LIMIT_REPLY_DELAY_SECONDS", 0)
    baseline = login(client, "rate-limited", "wrong-password")
    assert_account_error(baseline, 429, "retry_later")

    monkeypatch.setattr(auth_router, "RATE_LIMIT_REPLY_DELAY_SECONDS", 0.3)
    started = monotonic()
    delayed = login(client, "rate-limited", "wrong-password")
    assert monotonic() - started >= 0.3
    assert delayed.status_code == baseline.status_code
    assert delayed.content == baseline.content
    assert delayed.headers["Retry-After"] == baseline.headers["Retry-After"]


def test_401_reply_is_not_delayed(client, monkeypatch):
    monkeypatch.setattr(auth_router, "RATE_LIMIT_REPLY_DELAY_SECONDS", 1.0)
    started = monotonic()
    response = client.get("/api/auth/me")
    assert monotonic() - started < 1.0
    assert response.status_code == 401


def test_429_wait_releases_gates_and_database(limited_login, monkeypatch):
    monkeypatch.setattr(auth_router, "RATE_LIMIT_REPLY_DELAY_SECONDS", 2.0)
    get_session = auth_router.db_manager.get_session
    open_sessions = 0

    @asynccontextmanager
    async def track_session(*, write=False):
        nonlocal open_sessions
        open_sessions += 1
        try:
            async with get_session(write=write) as session:
                yield session
        finally:
            open_sessions -= 1

    monkeypatch.setattr(auth_router.db_manager, "get_session", track_session)

    async def exercise():
        async with async_browser() as limited, async_browser() as other:
            waiting = asyncio.create_task(limited.post("/api/auth/login", json=limited_login))
            try:
                await wait_for(lambda: auth_router._rate_limit_replies_waiting == 1)
                assert_idle()
                assert open_sessions == 0
                response = await asyncio.wait_for(other.post("/api/auth/register", json={
                    "username": "other-user", "password": "other-password",
                }), timeout=1.5)
                assert response.status_code == 200, response.text
                assert not waiting.done()
            finally:
                assert_account_error(await waiting, 429, "retry_later")

    asyncio.run(exercise())


def test_429_replies_beyond_the_waiting_limit_skip_the_delay(limited_login, monkeypatch):
    monkeypatch.setattr(auth_router, "RATE_LIMIT_REPLY_DELAY_SECONDS", 2.0)
    monkeypatch.setattr(auth_router, "RATE_LIMIT_REPLY_MAX_WAITING", 2)

    async def exercise():
        async with async_browser() as browser:
            waiting = [asyncio.create_task(browser.post("/api/auth/login", json=limited_login)) for _ in range(2)]
            try:
                await wait_for(lambda: auth_router._rate_limit_replies_waiting == 2)
                bypassed = await asyncio.wait_for(browser.post("/api/auth/login", json=limited_login), timeout=1.5)
                assert_account_error(bypassed, 429, "retry_later")
                assert all(not task.done() for task in waiting)
            finally:
                replies = await asyncio.gather(*waiting)
            for reply in replies:
                assert_account_error(reply, 429, "retry_later")
            assert auth_router._rate_limit_replies_waiting == 0

    asyncio.run(exercise())


@pytest.mark.parametrize("use_unique_constraint", [False, True], ids=["name-check", "unique-constraint"])
def test_duplicate_registration_reply_is_delayed_without_changing_body(client, monkeypatch, use_unique_constraint):
    assert register(client, "existing-user").status_code == 200
    if use_unique_constraint:
        # A legacy row without its normalized name reaches the database constraint.
        with closing(sqlite3.connect(client.db_path)) as db, db:
            db.execute("UPDATE users SET username_normalized = NULL WHERE username = ?", ("existing-user",))
        # Keep bcrypt time from counting toward the expected delay.
        monkeypatch.setattr(auth_router.crypto_utils, "hash_password", lambda _: "unused")

    monkeypatch.setattr(auth_router, "RATE_LIMIT_REPLY_DELAY_SECONDS", 0)
    baseline = register(client, "existing-user")
    assert_account_error(baseline, 400, "duplicate_user")

    monkeypatch.setattr(auth_router, "RATE_LIMIT_REPLY_DELAY_SECONDS", 0.3)
    started = monotonic()
    delayed = register(client, "existing-user")
    assert monotonic() - started >= 0.3
    assert delayed.status_code == baseline.status_code
    assert delayed.content == baseline.content


def test_new_registration_and_invalid_password_replies_are_not_delayed(client, monkeypatch):
    monkeypatch.setattr(auth_router, "RATE_LIMIT_REPLY_DELAY_SECONDS", 2.0)
    started = monotonic()
    response = register(client, "new-user")
    assert monotonic() - started < 2.0
    assert response.status_code == 200

    started = monotonic()
    response = client.post("/api/auth/register", json={"username": "other-user", "password": "short"})
    assert monotonic() - started < 2.0
    assert_account_error(response, 400, "invalid_input", message="password_too_short")
