import auth_router


def test_login_hash_admissions_per_window_below_failure_capacity():
    assert (
        auth_router.LOGIN_FAILURE_WINDOW.total_seconds() / auth_router.LOGIN_HASH_INTERVAL
        < auth_router.LOGIN_FAILURE_CAPACITY
    )


import sqlite3
from contextlib import closing
from datetime import datetime, timedelta
from os import urandom
from time import sleep

from test_user_registration import (
    PASSWORD, assert_account_error, login, other_browser, register,
)


def fill_failure_rows(db_path, marker, count):
    """Put live failure rows whose key starts with the given frame marker byte."""
    expires = (datetime.utcnow() + timedelta(minutes=1)).isoformat(sep=" ")
    with closing(sqlite3.connect(db_path)) as db, db:
        db.executemany(
            "INSERT INTO login_failures (key, count, expires_at) VALUES (?, 1, ?)",
            [(bytes([marker]) + urandom(31), expires) for _ in range(count)],
        )


def guesses_are_counted(browser, name):
    """Five wrong guesses answer 401 and the sixth is refused with 429."""
    for _ in range(5):
        assert_account_error(login(browser, name, "wrong-password-1"), 401, "invalid_credentials")
    refused = login(browser, name, "wrong-password-1")
    assert_account_error(refused, 429, "retry_later")
    assert 1 <= int(refused.headers["retry-after"]) <= 60


def test_7_full_device_session_frame_does_not_disable_account_and_name_limits(client):
    assert register(client, "alice").status_code == 200
    fill_failure_rows(client.db_path, 0x02, auth_router.LOGIN_FAILURE_CAPACITY)
    with other_browser() as known_name, other_browser() as unknown_name:
        guesses_are_counted(known_name, "alice")
        guesses_are_counted(unknown_name, "nobody-by-this-name")


def test_7_attack_with_recognized_devices_fills_the_table_and_guesses_still_count(client, monkeypatch):
    monkeypatch.setattr(auth_router, "LOGIN_FAILURE_CAPACITY", 6)
    assert register(client, "alice").status_code == 200
    assert register(client, "mallory").status_code == 200
    cookies = []
    for _ in range(6):
        with other_browser() as browser:
            assert login(browser, "mallory").status_code == 200
            cookies.append(browser.cookies.get(auth_router.DEVICE_COOKIE_NAME))
        sleep(auth_router.LOGIN_HASH_INTERVAL)
    for cookie in cookies:
        with other_browser() as device:
            device.cookies.set(auth_router.DEVICE_COOKIE_NAME, cookie)
            assert_account_error(login(device, "mallory", "wrong-password-1"), 401, "invalid_credentials")
    with other_browser() as guesser:
        guesses_are_counted(guesser, "alice")


import asyncio
from contextlib import asynccontextmanager
from hashlib import sha256
from threading import Event, current_thread
from time import monotonic

import httpx
import pytest
from fastapi import HTTPException

from database import CryptoUtils
from main import app


AUTH = "/api/auth"
ADMIN = "/api/admin/users"
NEW_PASSWORD = "replacement-password"


def assert_idle():
    assert auth_router.owner_lane.active == 0
    assert auth_router.owner_lane.accounts == {}
    assert auth_router.login_hash_gate.active == 0
    assert auth_router.registration_gate.active == 0


def assert_retry(response):
    assert_account_error(response, 429, "retry_later")
    assert int(response.headers["Retry-After"]) >= 1


def assert_lane_retry(error):
    assert error.status_code == 429
    assert error.detail["code"] == "retry_later"
    assert int(error.headers["Retry-After"]) >= 1


async def wait_for(predicate):
    async def wait():
        while not predicate():
            await asyncio.sleep(0.005)
    await asyncio.wait_for(wait(), timeout=5)


def test_owner_lane_admission_order_limit_timeout_and_cancellation():
    lane = auth_router.OwnerLane(2, 0.5, 4)

    async def exercise():
        await lane.acquire(1)
        await lane.acquire(1)
        first = asyncio.create_task(lane.acquire(1))
        cancelled = asyncio.create_task(lane.acquire(1))
        last = asyncio.create_task(lane.acquire(2))
        expired = asyncio.create_task(lane.acquire(3))
        await wait_for(lambda: lane.accounts == {1: 4, 2: 1, 3: 1})
        assert lane.active == 2
        with pytest.raises(HTTPException) as refused:
            await lane.acquire(1)
        assert_lane_retry(refused.value)
        assert all(not task.done() for task in (first, cancelled, last, expired))

        cancelled.cancel()
        with pytest.raises(asyncio.CancelledError):
            await cancelled
        assert lane.accounts == {1: 3, 2: 1, 3: 1}
        lane.release(1)
        await first
        assert lane.active == 2 and not last.done()
        lane.release(1)
        await last
        assert lane.active == 2
        with pytest.raises(HTTPException) as timeout:
            await expired
        assert_lane_retry(timeout.value)
        assert lane.accounts == {1: 1, 2: 1}
        lane.release(1)
        lane.release(2)
        assert lane.active == 0 and lane.accounts == {}

        await lane.acquire(1)
        await lane.acquire(2)
        woken = asyncio.create_task(lane.acquire(3))
        next_in_line = asyncio.create_task(lane.acquire(4))
        await wait_for(lambda: lane.accounts == {1: 1, 2: 1, 3: 1, 4: 1})
        lane.release(1)
        woken.cancel()
        with pytest.raises(asyncio.CancelledError):
            await woken
        await next_in_line
        assert lane.active == 2 and lane.accounts == {2: 1, 4: 1}
        lane.release(2)
        lane.release(4)
        assert lane.active == 0 and lane.accounts == {}

    try:
        asyncio.run(exercise())
    finally:
        lane.executor.shutdown()


@pytest.fixture()
def fast_passwords(monkeypatch, client):
    # These tests check admission and database changes. K2 uses cost-12 bcrypt.
    crypto = auth_router.crypto_utils
    monkeypatch.setattr(crypto, "hash_password", lambda password: password)
    monkeypatch.setattr(crypto, "verify_password", lambda password, digest: password == digest)


def async_browser(cookies=None):
    return httpx.AsyncClient(
        base_url="https://testserver",
        transport=httpx.ASGITransport(app=app, raise_app_exceptions=False, client=("127.0.0.1", 12345)),
        cookies=cookies,
    )


@asynccontextmanager
async def occupy(gate, *accounts):
    if accounts:
        for account in accounts:
            await gate.acquire(account)
    else:
        for _ in range(gate.concurrency):
            await gate.acquire()
    try:
        yield
    finally:
        if accounts:
            for account in accounts:
                gate.release(account)
        else:
            for _ in range(gate.concurrency):
                gate.release()


@pytest.fixture(params=["login", "patch", "delete", "setup"])
def owner_request(request, client, fast_passwords):
    assert register(client, "admin").status_code == 200
    route = request.param
    with other_browser() as member:
        if route == "setup":
            assert login(client, "admin").status_code == 200
            invited = client.post(ADMIN, json={"username": "member"})
            assert invited.status_code == 201
            assert login(member, "member", invited.json()["passphrase"]).status_code == 200
        else:
            assert register(client, "member").status_code == 200
            assert login(member, "member").status_code == 200
        account = member.get(AUTH + "/me").json()["id"]
        cookies = dict(member.cookies)
    if route == "login":
        cookies.pop(auth_router.SESSION_COOKIE_NAME)
    return route, account, cookies


async def send_owner_request(browser, route, *, wrong=False):
    password = "wrong" if wrong else PASSWORD
    if route == "login":
        return await browser.post(AUTH + "/login", json={"username": "member", "password": password})
    if route == "patch":
        return await browser.patch(AUTH + "/me", json={"current_password": password, "password": NEW_PASSWORD})
    if route == "delete":
        return await browser.request("DELETE", AUTH + "/me", json={"password": password})
    assert route == "setup"
    return await browser.post(AUTH + "/password", json={"password": "short" if wrong else NEW_PASSWORD})


@pytest.mark.parametrize("outcome", ["success", "wrong", "exception", "cancel", "cancel-wait", "timeout"])
def test_owner_requests_release_slots(owner_request, outcome, monkeypatch):
    route, account, cookies = owner_request
    lane = auth_router.owner_lane
    crypto = auth_router.crypto_utils
    original_verify = crypto.verify_password
    original_hash = crypto.hash_password
    acquire = lane.acquire
    entered = []
    hashing = Event()
    finish = Event()
    calls = []

    async def counted(user_id):
        if user_id == account:
            entered.append(user_id)
        await acquire(user_id)

    def observe(function, *args):
        assert current_thread().name.startswith("owner-hash")
        assert lane.active == 1 and lane.accounts == {account: 1}
        calls.append(function)
        # For PATCH, exercise the same slot during the second bcrypt operation.
        if route != "patch" or function is original_hash:
            if outcome == "exception":
                raise RuntimeError("test bcrypt error")
            if outcome == "cancel":
                hashing.set()
                assert finish.wait(5)
        return function(*args)

    monkeypatch.setattr(crypto, "verify_password", lambda *args: observe(original_verify, *args))
    monkeypatch.setattr(crypto, "hash_password", lambda *args: observe(original_hash, *args))
    monkeypatch.setattr(lane, "acquire", counted)

    async def exercise():
        async with async_browser(cookies) as browser:
            if outcome in ("timeout", "cancel-wait"):
                monkeypatch.setattr(lane, "max_wait", 0.05 if outcome == "timeout" else 5)
                async with occupy(lane, 90, 91):
                    if outcome == "timeout":
                        assert_retry(await send_owner_request(browser, route))
                    else:
                        pending = asyncio.create_task(send_owner_request(browser, route))
                        await wait_for(lambda: lane.accounts.get(account) == 1)
                        pending.cancel()
                        with pytest.raises(asyncio.CancelledError):
                            await pending
                    assert lane.active == 2 and lane.accounts == {90: 1, 91: 1}
                assert not calls
            elif outcome == "cancel":
                pending = asyncio.create_task(send_owner_request(browser, route))
                try:
                    assert await asyncio.to_thread(hashing.wait, 5)
                    pending.cancel()
                    with pytest.raises(asyncio.CancelledError):
                        await pending
                    assert lane.active == 1 and lane.accounts == {account: 1}
                finally:
                    finish.set()
                    await wait_for(lambda: lane.active == 0)
            else:
                answer = await send_owner_request(browser, route, wrong=outcome == "wrong")
                status = {"success": 200, "wrong": 400 if route == "setup" else 401, "exception": 500}
                assert answer.status_code == status[outcome], answer.text
            assert_idle()

    asyncio.run(exercise())
    assert entered == ([] if outcome == "wrong" and route == "setup" else [account])
    if outcome in ("success", "cancel", "exception"):
        expected = [original_hash] if route == "setup" else [original_verify]
        if route == "patch":
            expected.append(original_hash)
        assert calls == expected


@pytest.mark.parametrize("route", ["login", "register"])
def test_anonymous_and_registration_slots_stay_occupied_until_bcrypt_finishes(client, monkeypatch, route):
    gate = auth_router.login_hash_gate if route == "login" else auth_router.registration_gate
    crypto = auth_router.crypto_utils
    hashing = Event()
    finish = Event()

    def hold(*_):
        hashing.set()
        assert finish.wait(5)
        return False if route == "login" else PASSWORD

    monkeypatch.setattr(crypto, "verify_password" if route == "login" else "hash_password", hold)

    async def exercise():
        async with async_browser() as browser:
            pending = asyncio.create_task(browser.post(
                f"{AUTH}/{route}", json={"username": "member", "password": PASSWORD},
            ))
            try:
                assert await asyncio.to_thread(hashing.wait, 5)
                pending.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await pending
                assert gate.active == 1
            finally:
                finish.set()
                await wait_for(lambda: gate.active == 0)
        assert_idle()

    asyncio.run(exercise())


def budget_key(prefix, token):
    return b"\x02" + sha256(prefix + CryptoUtils.hash_session_token(token)).digest()[:31]


def write_failures(db_path, rows):
    with closing(sqlite3.connect(db_path)) as db, db:
        db.executemany("INSERT INTO login_failures VALUES (?, ?, ?)", rows)


@pytest.mark.parametrize("route", ["login", "patch", "delete"])
@pytest.mark.parametrize("already_exhausted", [True, False])
def test_owner_checks_failure_budget_before_and_after_wait(client, fast_passwords, monkeypatch, route, already_exhausted):
    assert register(client, "member").status_code == 200
    assert login(client, "member").status_code == 200
    cookies = dict(client.cookies)
    account = client.get(AUTH + "/me").json()["id"]
    if route == "login":
        cookies.pop(auth_router.SESSION_COOKIE_NAME)
        key = budget_key(b"device:", cookies[auth_router.DEVICE_COOKIE_NAME])
    else:
        key = budget_key(b"session:", cookies[auth_router.SESSION_COOKIE_NAME])
    lane = auth_router.owner_lane
    entered = []
    acquire = lane.acquire

    async def counted(user_id):
        entered.append(user_id)
        await acquire(user_id)

    def exhaust():
        expiry = datetime.utcnow() + timedelta(seconds=45)
        write_failures(client.db_path, [(key, auth_router.LOGIN_FAILURE_LIMIT, expiry)])

    def unexpected(*_):
        pytest.fail("An exhausted budget reached bcrypt")

    monkeypatch.setattr(auth_router.crypto_utils, "verify_password", unexpected)
    monkeypatch.setattr(lane, "acquire", counted)

    async def exercise():
        async with async_browser(cookies) as browser:
            if already_exhausted:
                exhaust()
                assert_retry(await send_owner_request(browser, route))
                assert not entered
            else:
                for blocker in (90, 91):
                    await acquire(blocker)
                pending = asyncio.create_task(send_owner_request(browser, route))
                try:
                    await wait_for(lambda: lane.accounts.get(account) == 1)
                    with closing(sqlite3.connect(client.db_path)) as db:
                        assert db.execute("SELECT COUNT(*) FROM login_failures").fetchone() == (0,)
                    exhaust()
                finally:
                    lane.release(90)
                    lane.release(91)
                assert_retry(await pending)
                assert entered == [account]
            assert_idle()

    asyncio.run(exercise())


def test_per_account_limit_rejects_fifth_login_and_admits_another_user(client, fast_passwords, monkeypatch):
    tokens = {}
    for name in ("member", "other"):
        assert register(client, name).status_code == 200
        with other_browser() as browser:
            assert login(browser, name).status_code == 200
            tokens[name] = browser.cookies.get(auth_router.DEVICE_COOKIE_NAME)
    lane = auth_router.owner_lane
    finish = Event()
    original = auth_router.crypto_utils.verify_password

    def verify(password, digest):
        if password == "hold":
            assert finish.wait(5)
            return True
        return original(password, digest)

    monkeypatch.setattr(auth_router.crypto_utils, "verify_password", verify)

    async def sign_in(name, password):
        async with async_browser({auth_router.DEVICE_COOKIE_NAME: tokens[name]}) as browser:
            return await browser.post(AUTH + "/login", json={"username": name, "password": password})

    async def exercise():
        pending = [asyncio.create_task(sign_in("member", "hold")) for _ in range(4)]
        try:
            await wait_for(lambda: 4 in lane.accounts.values() and lane.active == 2)
            assert_retry(await asyncio.wait_for(sign_in("member", "hold"), timeout=2))
            other = asyncio.create_task(sign_in("other", PASSWORD))
            await wait_for(lambda: sorted(lane.accounts.values()) == [1, 4])
        finally:
            finish.set()
            answers = await asyncio.gather(*pending)
        assert all(answer.status_code == 200 for answer in answers), [answer.text for answer in answers]
        assert (await other).status_code == 200
        assert_idle()

    asyncio.run(exercise())


def test_k1_login_registration_and_password_change_use_independent_lanes(client, fast_passwords):
    assert register(client, "member").status_code == 200
    assert login(client, "member").status_code == 200

    async def exercise():
        async with async_browser(dict(client.cookies)) as browser:
            async with occupy(auth_router.login_hash_gate):
                async with occupy(auth_router.registration_gate):
                    assert (await send_owner_request(browser, "login")).status_code == 200
                    assert (await browser.get(AUTH + "/me")).status_code == 200
                    assert (await send_owner_request(browser, "patch")).status_code == 200
                assert (await browser.post(AUTH + "/register", json={
                    "username": "newcomer", "password": PASSWORD,
                })).status_code == 200
        assert_idle()

    asyncio.run(exercise())


def test_k2_thirty_simultaneous_logins_from_remembered_and_new_devices(client):
    names = [f"member-{index}" for index in range(30)]
    digest = CryptoUtils.hash_password(PASSWORD)
    tokens = {name: urandom(32).hex() for name in names}
    expires = datetime.utcnow() + timedelta(days=1)
    with closing(sqlite3.connect(client.db_path)) as db, db:
        for name, token in tokens.items():
            account = db.execute(
                "INSERT INTO users (public_id, username, username_normalized, password_hash) VALUES (?, ?, ?, ?)",
                (urandom(16).hex(), name, name, digest),
            ).lastrowid
            db.execute("INSERT INTO login_devices VALUES (?, ?, ?)",
                       (CryptoUtils.hash_session_token(token), account, expires))

    async def sign_in(name, remembered, deadline=None):
        cookies = {auth_router.DEVICE_COOKIE_NAME: tokens[name]} if remembered else None
        async with async_browser(cookies) as browser:
            first_status = None
            while True:
                answer = await browser.post(AUTH + "/login", json={"username": name, "password": PASSWORD})
                if first_status is None:
                    first_status = answer.status_code
                if deadline is None or answer.status_code != 429:
                    assert answer.status_code == 200, answer.text
                    return first_status
                assert_retry(answer)
                delay = int(answer.headers["Retry-After"])
                assert monotonic() + delay < deadline
                await asyncio.sleep(delay)

    async def exercise():
        remembered = await asyncio.gather(*(sign_in(name, True) for name in names))
        assert remembered == [200] * 30
        assert_idle()
        deadline = monotonic() + 60
        first = await asyncio.wait_for(
            asyncio.gather(*(sign_in(name, False, deadline) for name in names)), timeout=60,
        )
        assert 429 in first
        assert_idle()

    asyncio.run(exercise())


def test_k6_admin_recovery_works_when_all_login_lanes_are_occupied(client, fast_passwords):
    assert register(client, "admin").status_code == 200
    assert register(client, "member").status_code == 200
    assert login(client, "admin").status_code == 200

    async def exercise():
        async with async_browser(dict(client.cookies)) as browser:
            async with (
                occupy(auth_router.login_hash_gate),
                occupy(auth_router.registration_gate),
                occupy(auth_router.owner_lane, 90, 91),
            ):
                users = (await browser.get(ADMIN)).json()["users"]
                member = next(user["id"] for user in users if user["username"] == "member")
                created = await browser.post(ADMIN, json={"username": "invited"})
                assert created.status_code == 201, created.text
                invited = created.json()["user"]["id"]
                for path in (f"{invited}/passphrase", f"{member}/reset-password", f"{member}/disable"):
                    answer = await browser.post(f"{ADMIN}/{path}")
                    assert answer.status_code == 200, answer.text
        assert_idle()

    asyncio.run(exercise())


def test_k7_failure_frame_capacity_and_key_prefixes(client, fast_passwords, monkeypatch):
    monkeypatch.setattr(auth_router, "LOGIN_FAILURE_CAPACITY", 3)
    assert register(client, "member").status_code == 200
    assert login(client, "member").status_code == 200
    cookies = dict(client.cookies)
    device_key = budget_key(b"device:", cookies[auth_router.DEVICE_COOKIE_NAME])
    session_key = budget_key(b"session:", cookies[auth_router.SESSION_COOKIE_NAME])
    with other_browser() as fresh:
        known = login(fresh, "member", "wrong")
        unknown = login(fresh, "unknown", "wrong")
        assert known.status_code == unknown.status_code == 401
        assert known.json() == unknown.json()
    with closing(sqlite3.connect(client.db_path)) as db:
        public_id = db.execute("SELECT public_id FROM users WHERE username = 'member'").fetchone()[0]
        keys = {key for key, in db.execute("SELECT key FROM login_failures")}
        assert keys == {
            b"\x01" + sha256(b"account:" + public_id.encode()).digest()[:31],
            b"\x01" + sha256(b"name:unknown").digest()[:31],
        }
        assert all(len(key) == 32 for key in keys)
    fill_failure_rows(client.db_path, 0x01, 1)
    earliest = datetime.utcnow() + timedelta(seconds=40)
    first, second, latest = (b"\x02" + bytes([value]) * 31 for value in (0, 1, 2))
    write_failures(client.db_path, [
        (first, 1, earliest),
        (second, 1, earliest),
        (latest, 1, earliest + timedelta(seconds=5)),
    ])

    with other_browser() as fresh:
        known = login(fresh, "member", "wrong")
        unknown = login(fresh, "other-unknown", "wrong")
        assert known.status_code == unknown.status_code == 401
        assert known.json() == unknown.json()
        assert login(fresh, "member").status_code == 200

    assert_account_error(login(client, "member", "wrong"), 401, "invalid_credentials")
    with closing(sqlite3.connect(client.db_path)) as db:
        keys = {key for key, in db.execute("SELECT key FROM login_failures") if key.startswith(b"\x02")}
        assert keys == {second, latest, device_key}
    assert_account_error(client.patch(AUTH + "/me", json={"current_password": "wrong"}), 401, "invalid_credentials")
    with closing(sqlite3.connect(client.db_path)) as db:
        keys = {key for key, in db.execute("SELECT key FROM login_failures") if key.startswith(b"\x02")}
        assert keys == {latest, device_key, session_key}
        assert all(len(key) == 32 for key in keys)
    assert_idle()


def test_session_limit_keeps_latest_twenty_and_removes_lowest_id_on_expiry_ties(client, fast_passwords):
    assert register(client, "member").status_code == 200
    tokens = []
    for _ in range(25):
        assert login(client, "member").status_code == 200
        tokens.append(CryptoUtils.hash_session_token(client.cookies.get(auth_router.SESSION_COOKIE_NAME)))
    with closing(sqlite3.connect(client.db_path)) as db, db:
        rows = db.execute("SELECT id, token FROM sessions ORDER BY id").fetchall()
        assert len(rows) == auth_router.SESSION_ACCOUNT_LIMIT == 20
        assert [token for _, token in rows] == tokens[-20:]
        db.execute("UPDATE sessions SET expires_at = ?", (datetime.utcnow() + timedelta(days=3),))
    assert login(client, "member").status_code == 200
    newest = CryptoUtils.hash_session_token(client.cookies.get(auth_router.SESSION_COOKIE_NAME))
    with closing(sqlite3.connect(client.db_path)) as db:
        assert db.execute("SELECT token FROM sessions ORDER BY id").fetchall() == [
            (token,) for token in tokens[-19:] + [newest]
        ]
    assert client.get(AUTH + "/me").status_code == 200
    assert_idle()
