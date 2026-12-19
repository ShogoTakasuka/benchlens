"""Tests for the account safety contracts A20–A29."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta
from hashlib import sha256
from pathlib import Path
import os
import shutil
import sqlite3
import subprocess
import sys
from threading import Event
from time import monotonic

import bcrypt
import pytest

import auth_router
from database import CryptoUtils, DatabaseManager
import llm_registry
import main
from manage_users import RecoveryListener, recovery_socket
from test_llm_registry import public_id_for
from test_user_registration import (
    ME, PASSWORD, USERS, accounts, action, assert_account_error, create, login, other_browser, register,
)


@pytest.mark.parametrize("pending", [False, True])
def test_reset_admin_cannot_be_the_only_remaining_admin(logged_in, monkeypatch, pending):
    assert register(logged_in, "member").status_code == 200
    member = accounts(logged_in)["member"]
    assert action(logged_in, member, "make-admin").status_code == 200
    if pending:
        def fail_cleanup(_):
            raise OSError("test failure")

        monkeypatch.setattr(llm_registry, "purge_user", fail_cleanup)
    assert action(logged_in, member, "reset-password").status_code == (500 if pending else 200)
    owner = accounts(logged_in)["alice"]
    for operation in ("disable", "make-user"):
        assert_account_error(action(logged_in, owner, operation), 409, "last_admin")
    assert_account_error(
        logged_in.request("DELETE", ME, json={"password": "secret123456"}), 409, "last_admin",
    )


def test_A20_reset_revokes_all_credentials_and_keeps_llm_selections(logged_in, caplog):
    owner = logged_in
    with other_browser() as target, other_browser() as second:
        assert register(target, "member").status_code == 200
        assert login(target, "member").status_code == 200
        assert login(second, "member").status_code == 200
        rows = accounts(owner)
        member = rows["member"]
        assert_account_error(action(owner, rows["alice"], "reset-password"), 409, "invalid_action")
        profile = target.post("/api/profiles", json={
            "name": "Lab", "server_url": "https://elab.example.org", "api_key": "test-key",
        })
        assert profile.status_code == 200
        profile_id = profile.json()["id"]
        assert target.post(f"/api/profiles/{profile_id}/connect").status_code == 200
        public_id = public_id_for(owner, "member")
        admin_id = public_id_for(owner, "alice")
        with closing(sqlite3.connect(owner.db_path)) as db, db:
            db.execute("UPDATE users SET llm_choice = 'chosen' WHERE public_id = ?", (public_id,))
            db.execute("INSERT INTO llm_model_choices VALUES (?, 'chosen', 'saved-model')", (public_id,))
        home = Path(llm_registry._registry.login_root) / public_id
        home.mkdir(parents=True)
        (home / "login-file").touch()

        with caplog.at_level("INFO", logger="auth_router"):
            response = action(owner, member, "reset-password")
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
        phrase = response.json()["passphrase"]
        assert f"actor={admin_id[:8]} user={public_id[:8]}" in caplog.text
        assert all(secret not in caplog.text for secret in (phrase, public_id, admin_id))
        assert target.get(ME).status_code == second.get(ME).status_code == 401
        assert not home.exists()
        with closing(sqlite3.connect(owner.db_path)) as db:
            assert db.execute("SELECT COUNT(*) FROM profiles WHERE user_id = ?", (member["id"],)).fetchone() == (0,)
            assert db.execute("SELECT COUNT(*) FROM sessions WHERE user_id = ?", (member["id"],)).fetchone() == (0,)
            assert db.execute("SELECT COUNT(*) FROM login_devices WHERE user_id = ?", (member["id"],)).fetchone() == (0,)
            assert db.execute("SELECT llm_choice FROM users WHERE id = ?", (member["id"],)).fetchone() == ("chosen",)
            assert db.execute("SELECT model FROM llm_model_choices").fetchone() == ("saved-model",)
            digest, expires = db.execute(
                "SELECT passphrase_hash, passphrase_expires_at FROM users WHERE id = ?", (member["id"],),
            ).fetchone()
            assert digest != phrase
            assert timedelta(hours=23, minutes=59) < datetime.fromisoformat(expires) - datetime.utcnow() <= timedelta(hours=24)
        assert_account_error(login(target, "member"), 401, "invalid_credentials")
        assert login(target, "member", phrase).json()["password_setup_required"] is True
        assert_account_error(target.get("/api/profiles"), 403, "password_required")
        assert_account_error(login(second, "member", phrase), 401, "invalid_credentials")
        assert target.post("/api/auth/password", json={"password": "new-password"}).status_code == 200
        assert target.get("/api/profiles").json() == []


def test_A20_failed_cleanup_blocks_reissue_and_can_be_retried(logged_in, monkeypatch):
    assert register(logged_in, "member").status_code == 200
    member = accounts(logged_in)["member"]

    def fail(_public_id):
        raise OSError

    with monkeypatch.context() as patch:
        patch.setattr(llm_registry, "purge_user", fail)
        assert_account_error(action(logged_in, member, "reset-password"), 500, "reset_failed")
    assert accounts(logged_in)["member"]["password_reset_pending"] is True
    assert_account_error(action(logged_in, member, "passphrase"), 409, "invalid_action")
    assert_account_error(login(logged_in, "member"), 401, "invalid_credentials")
    assert action(logged_in, member, "reset-password").status_code == 200
    assert accounts(logged_in)["member"]["password_reset_pending"] is False


def test_A20_inflight_profile_creation_cannot_restore_revoked_credentials(logged_in, monkeypatch):
    assert register(logged_in, "member").status_code == 200
    member = accounts(logged_in)["member"]
    validating, release = Event(), Event()

    async def slow_validation(_url):
        validating.set()
        assert await asyncio.to_thread(release.wait, 10)

    monkeypatch.setattr(main, "validate_profile_server_url", slow_validation)
    with other_browser() as target, ThreadPoolExecutor(max_workers=1) as worker:
        assert login(target, "member").status_code == 200
        profile = worker.submit(target.post, "/api/profiles", json={
            "name": "Lab", "server_url": "https://elab.example.org", "api_key": "test-key",
        })
        try:
            assert validating.wait(5)
            assert action(logged_in, member, "reset-password").status_code == 200
        finally:
            release.set()
        assert profile.result(timeout=5).status_code == 401
    with closing(sqlite3.connect(logged_in.db_path)) as db:
        assert db.execute("SELECT COUNT(*) FROM profiles").fetchone() == (0,)


def test_A23e_current_password_checks_use_the_owner_lane(logged_in, monkeypatch):
    gate = auth_router.OwnerLane(2, 15, 4)
    entered = []
    acquire = gate.acquire

    async def counted(account):
        entered.append(account)
        await acquire(account)

    async def unexpected():
        pytest.fail("Current password verification entered the anonymous queue")

    monkeypatch.setattr(gate, "acquire", counted)
    monkeypatch.setattr(auth_router, "owner_lane", gate)
    monkeypatch.setattr(auth_router.login_hash_gate, "acquire", unexpected)
    try:
        assert_account_error(logged_in.patch(ME, json={"current_password": "wrong"}), 401, "invalid_credentials")
        assert logged_in.request("DELETE", ME, json={"password": "wrong"}).status_code == 401
        account = logged_in.get(ME).json()["id"]
        assert entered == [account, account]
        assert gate.active == 0 and gate.accounts == {}
    finally:
        gate.executor.shutdown()


def test_A21_wrong_current_password_is_invalid_credentials(logged_in):
    response = logged_in.patch(ME, json={"password": "new-password", "current_password": "wrong"})
    assert_account_error(response, 401, "invalid_credentials")
    assert logged_in.get(ME).status_code == 200


@pytest.mark.parametrize("recognized", [True, False])
def test_A21_current_password_checks_are_limited_and_allow_logout(logged_in, monkeypatch, recognized):
    monkeypatch.setattr(auth_router, "LOGIN_FAILURE_LIMIT", 3)
    if not recognized:
        logged_in.cookies.delete(auth_router.DEVICE_COOKIE_NAME)
    for _ in range(2):
        assert_account_error(logged_in.patch(ME, json={"current_password": "wrong"}), 401, "invalid_credentials")
    assert logged_in.request("DELETE", ME, json={"password": "wrong"}).status_code == 401

    def unexpected_hash(*_):
        pytest.fail("An exhausted password confirmation budget reached bcrypt")

    monkeypatch.setattr(CryptoUtils, "verify_password", staticmethod(unexpected_hash))
    for method, field in (("PATCH", "current_password"), ("DELETE", "password")):
        refused = logged_in.request(method, ME, json={field: "secret123456"})
        assert_account_error(refused, 429, "retry_later")
        assert 1 <= int(refused.headers["Retry-After"]) <= 60
    assert logged_in.post("/api/auth/logout").status_code == 200
    assert logged_in.get(ME).status_code == 401


@pytest.mark.parametrize("invalid", [" alice", "alice\u3000", "al\x01ice", "ali\u200bce", "ali\ufe0fce"])
def test_A22_invalid_names_are_refused_on_each_write_path(logged_in, invalid):
    assert_account_error(register(logged_in, invalid), 400, "invalid_input")
    assert_account_error(create(logged_in, invalid), 400, "invalid_input")
    assert_account_error(
        logged_in.patch(ME, json={"username": invalid, "current_password": "secret123456"}),
        400, "invalid_input",
    )


@pytest.mark.parametrize("legacy", ["takasuka ", " sato", "ali\u200bce"])
def test_A22_accounts_with_names_the_new_rules_refuse_can_still_log_in(client, legacy):
    assert register(client, "alice").status_code == 200
    with closing(sqlite3.connect(client.db_path)) as db, db:
        db.execute("UPDATE users SET username = ?, username_normalized = ?", (legacy, legacy.casefold()))
    assert login(client, legacy).json()["username"] == legacy


def test_A22_normalized_names_are_indexed_and_legacy_collisions_still_log_in(client):
    assert register(client, "Alice").status_code == 200
    legacy_password = "あ" * 24 + "legacy-suffix"
    hashed = bcrypt.hashpw(legacy_password.encode()[:72], bcrypt.gensalt(rounds=12)).decode()
    with closing(sqlite3.connect(client.db_path)) as db, db:
        db.execute("DROP INDEX ix_users_username_normalized")
        db.execute("ALTER TABLE users DROP COLUMN username_normalized")
        db.execute(
            "INSERT INTO users (username, password_hash, public_id) VALUES (?, ?, ?)",
            ("alice", hashed, "a" * 32),
        )
    manager = DatabaseManager(f"sqlite+aiosqlite:///{client.db_path}")

    async def migrate_twice():
        await manager.init_db()
        await manager.close()
        with closing(sqlite3.connect(client.db_path)) as db, db:
            db.execute("UPDATE users SET username_normalized = NULL WHERE username = 'Alice'")
            db.execute("UPDATE users SET username_normalized = 'old-name' WHERE username = 'alice'")
        await manager.init_db()
        await manager.close()

    asyncio.run(migrate_twice())
    with closing(sqlite3.connect(client.db_path)) as db:
        assert db.execute("SELECT username, username_normalized FROM users ORDER BY id").fetchall() == [
            ("Alice", "alice"), ("alice", "alice"),
        ]
        plan = db.execute("EXPLAIN QUERY PLAN SELECT id FROM users WHERE username_normalized = 'alice'").fetchone()
        assert "ix_users_username_normalized" in plan[3]
    assert login(client, "Alice").json()["username"] == "Alice"
    assert login(client, "alice", legacy_password).json()["username"] == "alice"
    assert login(client, "ＡＬＩＣＥ").json()["username"] == "Alice"
    assert_account_error(register(client, "Ａlice"), 400, "duplicate_user")
    assert_account_error(create(client, "aLICE"), 400, "duplicate_user")
    assert register(client, "山田さん").status_code == 200
    assert_account_error(
        client.patch(ME, json={"username": "山田さん", "current_password": PASSWORD}), 400, "duplicate_user",
    )


def test_exact_username_unique_violation_returns_duplicate_user(logged_in):
    assert register(logged_in, "member").status_code == 200
    with closing(sqlite3.connect(logged_in.db_path)) as db, db:
        db.execute("UPDATE users SET username_normalized = NULL WHERE username = 'member'")
    assert_account_error(register(logged_in, "member"), 400, "duplicate_user")
    assert_account_error(create(logged_in, "member"), 400, "duplicate_user")
    assert_account_error(
        logged_in.patch(ME, json={"username": "member", "current_password": "secret123456"}), 400, "duplicate_user",
    )


def test_A23_device_budget_isolated_and_failures_expire(client, monkeypatch):
    monkeypatch.setattr(auth_router, "LOGIN_FAILURE_LIMIT", 2)
    assert register(client, "member").status_code == 200
    assert login(client, "member").status_code == 200
    cookie = client.cookies.get(auth_router.DEVICE_COOKIE_NAME)
    with closing(sqlite3.connect(client.db_path)) as db:
        stored = db.execute("SELECT token_hash FROM login_devices").fetchall()
        assert stored == [(sha256(cookie.encode()).digest(),)]
    with other_browser() as untrusted, other_browser() as trusted:
        trusted.cookies.set(auth_router.DEVICE_COOKIE_NAME, cookie)
        for _ in range(2):
            assert_account_error(login(untrusted, "ＭＥＭＢＥＲ", "wrong"), 401, "invalid_credentials")
        untrusted.cookies.set(auth_router.DEVICE_COOKIE_NAME, "0" * 64)
        refused = login(untrusted, "member")
        assert_account_error(refused, 429, "retry_later")
        assert 1 <= int(refused.headers["retry-after"]) <= 60
        assert login(trusted, "member").status_code == 200
        for _ in range(2):
            assert_account_error(login(trusted, "member", "wrong"), 401, "invalid_credentials")
        with monkeypatch.context() as exhausted:
            def unexpected_hash(*_):
                pytest.fail("An exhausted recognized device reached bcrypt")

            exhausted.setattr(CryptoUtils, "verify_password", staticmethod(unexpected_hash))
            assert_account_error(login(client, "member"), 429, "retry_later")
        with closing(sqlite3.connect(client.db_path)) as db, db:
            db.execute("UPDATE login_failures SET expires_at = '2000-01-01'")
        assert login(client, "member").status_code == 200
        assert login(untrusted, "member").status_code == 200


def test_A23_inputs_are_bounded_before_bcrypt_and_failure_keys_have_fixed_size(logged_in, monkeypatch):
    monkeypatch.setattr(auth_router, "LOGIN_FAILURE_CAPACITY", 3)
    calls = []

    def verify(*_):
        calls.append("verify")
        return False

    def hash_password(*_):
        pytest.fail("An oversized password reached bcrypt")

    monkeypatch.setattr(CryptoUtils, "hash_password", staticmethod(hash_password))
    monkeypatch.setattr(CryptoUtils, "verify_password", staticmethod(verify))
    assert login(logged_in, "alice", "a" * 101).status_code == 422
    assert login(logged_in, "a" * 256, PASSWORD).status_code == 422
    assert_account_error(login(logged_in, ""), 400, "invalid_input")
    assert logged_in.patch(ME, json={"current_password": "a" * 101, "password": PASSWORD}).status_code == 422
    too_long = {"username": "newuser", "password": "あ" * 25}
    assert_account_error(
        logged_in.post("/api/auth/register", json=too_long), 400, "invalid_input", message="password_too_many_bytes",
    )
    assert_account_error(
        logged_in.post("/api/auth/password", json=too_long), 400, "invalid_input", message="password_too_many_bytes",
    )
    assert_account_error(
        logged_in.patch(ME, json={"current_password": PASSWORD, "password": too_long["password"]}),
        400, "invalid_input", message="password_too_many_bytes",
    )
    assert not calls
    with other_browser() as browser:
        for i in range(6):
            assert_account_error(login(browser, "a" * 254 + str(i), "test"), 401, "invalid_credentials")
    assert len(calls) == 6
    with closing(sqlite3.connect(logged_in.db_path)) as db:
        assert db.execute("SELECT COUNT(*), MIN(length(key)), MAX(length(key)) FROM login_failures").fetchone() == (3, 32, 32)


def test_A23_attacker_cannot_reset_victim_budget_by_logging_into_own_account(logged_in, monkeypatch):
    monkeypatch.setattr(auth_router, "LOGIN_FAILURE_LIMIT", 2)
    assert register(logged_in, "member").status_code == 200
    for name in ("member", "ＭＥＭＢＥＲ"):
        assert_account_error(login(logged_in, name, "wrong"), 401, "invalid_credentials")
        assert login(logged_in, "alice", "secret123456").status_code == 200
    assert_account_error(login(logged_in, "member", "wrong"), 429, "retry_later")
    with other_browser() as fresh:
        assert_account_error(login(fresh, "member"), 429, "retry_later")


def test_A23_account_id_isolates_legacy_name_collisions_and_survives_rename(logged_in, monkeypatch):
    monkeypatch.setattr(auth_router, "LOGIN_FAILURE_LIMIT", 1)
    with closing(sqlite3.connect(logged_in.db_path)) as db, db:
        db.execute(
            "INSERT INTO users (username, username_normalized, password_hash, public_id) VALUES (?, ?, ?, ?)",
            ("Alice", "alice", CryptoUtils.hash_password(PASSWORD), "b" * 32),
        )
    with other_browser() as fresh:
        assert_account_error(login(fresh, "alice", "wrong"), 401, "invalid_credentials")
        assert login(fresh, "Alice").status_code == 200
        assert_account_error(login(fresh, "alice", "secret123456"), 429, "retry_later")
        assert logged_in.patch(ME, json={"username": "renamed", "current_password": "secret123456"}).status_code == 200
        assert_account_error(login(fresh, "renamed", "secret123456"), 429, "retry_later")


def test_A23_shared_browser_keeps_both_accounts_and_oldest_device_is_revoked(logged_in, monkeypatch):
    monkeypatch.setattr(auth_router, "DEVICE_ACCOUNT_LIMIT", 2)
    monkeypatch.setattr(auth_router, "LOGIN_FAILURE_LIMIT", 1)
    assert register(logged_in, "member").status_code == 200
    cookie = auth_router.DEVICE_COOKIE_NAME
    first = logged_in.cookies.get(cookie)
    assert login(logged_in, "member").status_code == 200
    assert logged_in.cookies.get(cookie).split(".")[0] == first

    with other_browser() as second, other_browser() as third, other_browser() as fresh:
        assert login(second, "alice", "secret123456").status_code == 200
        assert login(third, "alice", "secret123456").status_code == 200
        assert_account_error(login(fresh, "alice", "wrong"), 401, "invalid_credentials")
        assert_account_error(login(logged_in, "alice", "secret123456"), 429, "retry_later")
        assert login(logged_in, "member").status_code == 200
        assert login(second, "alice", "secret123456").status_code == 200

        assert second.patch(ME, json={"password": "new-password", "current_password": "secret123456"}).status_code == 200
        assert login(second, "alice", "new-password").status_code == 200
        assert_account_error(login(third, "alice", "new-password"), 429, "retry_later")
        assert logged_in.request("DELETE", ME, json={"password": PASSWORD}).status_code == 200
        with closing(sqlite3.connect(logged_in.db_path)) as db:
            assert db.execute("SELECT username FROM login_devices JOIN users ON users.id = login_devices.user_id").fetchall() == [
                ("alice",),
            ]
            assert db.execute("SELECT COUNT(*) FROM login_devices").fetchone() == (1,)


def test_stale_device_cookie_is_removed_before_trimming(logged_in, monkeypatch):
    monkeypatch.setattr(auth_router, "DEVICE_BROWSER_LIMIT", 2)
    cookie = auth_router.DEVICE_COOKIE_NAME
    first = logged_in.cookies.get(cookie)
    assert register(logged_in, "member").status_code == 200
    assert login(logged_in, "member").status_code == 200
    with closing(sqlite3.connect(logged_in.db_path)) as db, db:
        db.execute("DELETE FROM login_devices WHERE user_id = (SELECT id FROM users WHERE username = 'member')")
    response = login(logged_in, "member")
    assert response.status_code == 200
    kept, replacement = logged_in.cookies.get(cookie).split(".")
    if kept != first:
        pytest.fail("Refreshing a revoked device discarded another account's valid token")
    with closing(sqlite3.connect(logged_in.db_path)) as db:
        assert db.execute(
            "SELECT username FROM login_devices JOIN users ON users.id = login_devices.user_id WHERE token_hash = ?",
            (CryptoUtils.hash_session_token(replacement),),
        ).fetchone() == ("member",)


def test_A23_old_login_tables_are_recreated_without_dropping_full_sessions(logged_in):
    with closing(sqlite3.connect(logged_in.db_path)) as db, db:
        db.execute("DROP TABLE login_devices")
        db.execute("CREATE TABLE login_devices (token_hash BLOB PRIMARY KEY, expires_at DATETIME)")
        db.execute("INSERT INTO login_devices VALUES (randomblob(32), '2099-01-01')")
        db.execute("INSERT INTO login_failures VALUES (randomblob(32), 5, '2099-01-01')")
    manager = DatabaseManager(f"sqlite+aiosqlite:///{logged_in.db_path}")

    async def restart():
        await manager.init_db()
        await manager.close()

    asyncio.run(restart())
    with closing(sqlite3.connect(logged_in.db_path)) as db:
        assert db.execute("SELECT user_id FROM login_devices").fetchall() == []
        assert db.execute("SELECT COUNT(*) FROM login_failures").fetchone() == (0,)
    assert logged_in.get(ME).status_code == 200
    asyncio.run(restart())
    assert logged_in.get(ME).status_code == 200


def test_A23e_flood_preserves_waiting_rows_and_allows_login_from_new_device(logged_in, monkeypatch):
    monkeypatch.setattr(auth_router, "LOGIN_FAILURE_LIMIT", 1)
    monkeypatch.setattr(auth_router, "LOGIN_FAILURE_CAPACITY", 2)
    gate = auth_router.LoginHashGate(2, 0.025, 4)
    monkeypatch.setattr(auth_router, "login_hash_gate", gate)
    original = CryptoUtils.verify_password
    started = Event()
    start_times = []

    def verify(password, digest):
        if digest == auth_router.DUMMY_PASSWORD_HASH:
            start_times.append(monotonic())
            started.set()
            return False
        return original(password, digest)

    monkeypatch.setattr(CryptoUtils, "verify_password", staticmethod(verify))
    with other_browser() as attacker, other_browser() as fresh, ThreadPoolExecutor(1) as pool:
        def flood():
            for index in range(35):
                assert_account_error(login(attacker, f"unknown-{index}", "wrong"), 401, "invalid_credentials")

        try:
            flooding = pool.submit(flood)
            assert started.wait(5)
            assert login(fresh, "alice", "secret123456").status_code == 200
            flooding.result(timeout=15)
            assert start_times[-1] - start_times[0] >= 0.025 * 33
            assert_account_error(login(attacker, "unknown-0", "wrong"), 429, "retry_later")
        finally:
            gate.executor.shutdown()


def test_A23e_hash_gate_limits_concurrency_and_only_rejects_after_bounded_wait():
    gate = auth_router.LoginHashGate(2, 0.015, 0.15)

    async def queue():
        await gate.acquire()
        await gate.acquire()
        waiting = asyncio.create_task(gate.acquire())
        await asyncio.sleep(0.03)
        assert not waiting.done()
        gate.release()
        await asyncio.wait_for(waiting, timeout=1)
        started = monotonic()
        with pytest.raises(auth_router.HTTPException) as blocked:
            await gate.acquire()
        assert monotonic() - started >= gate.max_wait
        assert blocked.value.status_code == 429
        assert blocked.value.headers["Retry-After"] == "1"
        gate.release()
        gate.release()

    try:
        asyncio.run(queue())
    finally:
        gate.executor.shutdown()



def test_registration_checks_name_before_the_login_hash_gate_and_rechecks_afterward(logged_in, monkeypatch):
    gate = auth_router.LoginHashGate(1, 0, 0.05)
    monkeypatch.setattr(auth_router, "registration_gate", gate)
    asyncio.run(gate.acquire())
    try:
        assert_account_error(register(logged_in, "Ａlice"), 400, "duplicate_user")
        assert_account_error(register(logged_in, "member"), 429, "retry_later")
    finally:
        gate.release()

    def register_concurrent_name(_):
        assert gate.active == 1
        with closing(sqlite3.connect(logged_in.db_path, timeout=1)) as db, db:
            db.execute(
                "INSERT INTO users (username, username_normalized, password_hash, public_id) "
                "SELECT 'MEMBER', 'member', password_hash, ? FROM users WHERE username = 'alice'",
                ("c" * 32,),
            )
            return db.execute("SELECT password_hash FROM users WHERE username = 'MEMBER'").fetchone()[0]

    monkeypatch.setattr(CryptoUtils, "hash_password", staticmethod(register_concurrent_name))
    try:
        assert_account_error(register(logged_in, "member"), 400, "duplicate_user")
    finally:
        gate.executor.shutdown()


def test_A23f_A24_waiting_accounts_and_unknowns_match_and_each_hashes_once(logged_in, monkeypatch):
    monkeypatch.setattr(auth_router, "LOGIN_FAILURE_LIMIT", 1)
    assert register(logged_in, "member").status_code == 200
    issued = create(logged_in)
    assert issued.status_code == 201
    original = CryptoUtils.verify_password
    calls = []

    def verify(password, digest):
        calls.append(digest[:7])
        return original(password, digest)

    monkeypatch.setattr(CryptoUtils, "verify_password", staticmethod(verify))
    with other_browser() as browser:
        names = ("member", "invited", "unknown")
        for name in names:
            assert_account_error(login(browser, name, "wrong"), 401, "invalid_credentials")
        answers = []
        for name, password in zip(names, (PASSWORD, "wrong", "wrong")):
            answer = login(browser, name, password)
            assert_account_error(answer, 429, "retry_later")
            assert 1 <= int(answer.headers["Retry-After"]) <= 60
            answers.append(answer.json())
        assert answers[0] == answers[1] == answers[2]
        response = login(browser, "invited", issued.json()["passphrase"])
        assert response.status_code == 200
        assert response.json()["password_setup_required"]
        assert_account_error(login(browser, "invited", "wrong"), 429, "retry_later")
    assert calls == ["$2b$12$"] * 8


def test_A23_a_session_cannot_earn_device_cookies_or_fresh_password_budgets(logged_in, monkeypatch):
    monkeypatch.setattr(auth_router, "LOGIN_FAILURE_LIMIT", 3)
    name = auth_router.DEVICE_COOKIE_NAME
    statuses = []
    for _ in range(4):
        logged_in.cookies.delete(name)
        assert "set-cookie" not in logged_in.get(ME).headers
        statuses.append(logged_in.patch(ME, json={"current_password": "wrong"}).status_code)
    assert statuses == [401, 401, 401, 429]


@pytest.mark.parametrize("password, rule", [
    ("x" * 11, "password_too_short"),
    ("x" * 101, "password_too_many_chars"),
    ("あ" * 25, "password_too_many_bytes"),
], ids=["too-short", "too-many-characters", "too-many-bytes"])
def test_A29_new_password_errors_identify_the_rule_in_all_three_flows(logged_in, monkeypatch, password, rule):
    issued = create(logged_in)
    assert issued.status_code == 201
    with other_browser() as browser:
        assert login(browser, "invited", issued.json()["passphrase"]).status_code == 200

        def unexpected_bcrypt(*_):
            pytest.fail("An invalid new password reached bcrypt")

        monkeypatch.setattr(CryptoUtils, "hash_password", staticmethod(unexpected_bcrypt))
        monkeypatch.setattr(CryptoUtils, "verify_password", staticmethod(unexpected_bcrypt))
        responses = [
            logged_in.post("/api/auth/register", json={"username": "new-user", "password": password}),
            browser.post("/api/auth/password", json={"password": password}),
            logged_in.patch(ME, json={"password": password, "current_password": PASSWORD}),
        ]
        for response in responses:
            assert_account_error(response, 400, "invalid_input", message=rule)


def test_A29_legacy_short_password_still_logs_in_confirms_edits_and_deletes(logged_in):
    password = "short"
    assert register(logged_in, "member").status_code == 200
    with closing(sqlite3.connect(logged_in.db_path)) as db, db:
        db.execute("UPDATE users SET password_hash = ? WHERE username = 'member'", (CryptoUtils.hash_password(password),))
    with other_browser() as browser:
        assert login(browser, "member", password).status_code == 200
        assert browser.patch(ME, json={"username": "renamed", "current_password": password}).status_code == 200
        assert browser.request("DELETE", ME, json={"password": password}).status_code == 200


def test_A24_unknown_and_wrong_credentials_match_and_each_checks_bcrypt_once(client, monkeypatch):
    assert register(client, "owner").status_code == 200
    assert register(client, "pending-user").status_code == 200
    assert register(client, "disabled-user").status_code == 200
    with closing(sqlite3.connect(client.db_path)) as db, db:
        db.execute("UPDATE users SET status = 'pending' WHERE username = 'pending-user'")
        db.execute("UPDATE users SET status = 'disabled' WHERE username = 'disabled-user'")
    original = CryptoUtils.verify_password
    calls = []

    def verify(password, digest):
        calls.append(digest)
        return original(password, digest)

    monkeypatch.setattr(CryptoUtils, "verify_password", staticmethod(verify))
    answers = []
    for i, name in enumerate(("unknown", "owner", "pending-user", "disabled-user"), start=1):
        answer = login(client, name, "wrong")
        assert_account_error(answer, 401, "invalid_credentials")
        answers.append(answer.json())
        assert len(calls) == i
    assert all(answer == answers[0] for answer in answers)
    assert calls[0] == auth_router.DUMMY_PASSWORD_HASH
    assert all(digest.startswith("$2b$12$") for digest in calls)
    assert_account_error(login(client, "pending-user"), 403, "pending")
    assert_account_error(login(client, "disabled-user"), 403, "disabled")


def test_A25_only_names_outside_pages_cannot_use_and_listed_names_are_answered(client, monkeypatch):
    listed = main._parse_allowed_hosts(" https://Bench.example.org.:8443/, 実験.example.jp lab.example.org")
    assert listed == {"bench.example.org", "xn--rbt666l.example.jp", "lab.example.org"}
    for bad in ("*", "*.example.org", "[::1"):
        with pytest.raises(SystemExit, match="ALLOWED_HOSTS"):
            main._parse_allowed_hosts(bad)
    monkeypatch.setattr(main, "_ALLOWED_HOSTS", listed | {"testserver"})
    for host in ("localhost:8081", "127.0.0.1:8081", "192.168.1.20:8081", "100.64.0.7", "[::1]:8081",
                 "[fd00::1]", "app.localhost", "bench.example.org", "Bench.Example.org.:8443"):
        assert client.get("/api/config", headers={"Host": host}).status_code == 200, host
    for host in ("rebind.example:8081", "evil", "evil.local:8081", "x.bench.example.org", "bench.example.org.evil.test", "127.0.0.1.evil.test", "[::1"):
        for response in (
            client.get("/api/config", headers={"Host": host}),
            client.post("/api/auth/register", json={"username": "member", "password": PASSWORD},
                        headers={"Host": host, "Origin": f"http://{host}"}),
        ):
            assert response.status_code == 421, host
            assert "ALLOWED_HOSTS" in response.text
    assert client.get("/api/config").json()["first_registration"] is True


def test_A25_cross_site_writes_rejected_and_original_host_from_proxies_accepted(client, monkeypatch):
    monkeypatch.setattr(main, "_ALLOWED_HOSTS", frozenset({"public.test", "testserver"}))
    payload = {"username": "member", "password": PASSWORD}
    for origin in ("https://other.test", "https://testserver:5173", "null", "https://testserver/path"):
        response = client.post("/api/auth/register", json=payload, headers={"Origin": origin})
        assert_account_error(response, 403, "cross_site")
        detail = response.json()["detail"]
        assert "original Host" in detail["en"]
        for language in ("en", "ja"):
            assert "SESSION_COOKIE_SECURE=true" in detail[language]
            assert "https" in detail[language] and "localhost" in detail[language]
    assert client.get("/api/config", headers={"Origin": "https://other.test"}).status_code == 200
    assert client.post("/api/auth/register", json=payload).status_code == 200
    for host, origin in (("public.test", "https://public.test"), ("localhost:5173", "http://localhost:5173")):
        response = client.post("/api/auth/login", json=payload, headers={"Host": host, "Origin": origin})
        assert response.status_code == 200
    assert_account_error(
        client.patch(ME, json={"current_password": PASSWORD}, headers={"Origin": "https://wrong.test"}),
        403, "cross_site",
    )
    assert client.get(ME).status_code == 200


@pytest.mark.parametrize("path", ["/api/auth/register", "/api/auth/login", f"{USERS}/2/approve"])
@pytest.mark.parametrize("forwarded", [{}, {"X-Forwarded-Proto": "https"}])
def test_secure_http_origin_rejected(client, monkeypatch, path, forwarded):
    monkeypatch.setattr(main, "_ALLOWED_HOSTS", {"public.test"})
    monkeypatch.setattr(auth_router, "cookie_secure", True)
    headers = {"Host": "public.test", "Origin": "http://public.test", **forwarded}
    response = client.post(path, headers=headers, json={"username": "member", "password": PASSWORD})
    assert_account_error(response, 403, "cross_site")


@pytest.mark.parametrize("secure,host,origin", [
    (True, "public.test", "https://public.test"),
    (True, "public.test", "HTTPS://PUBLIC.TEST"),
    (True, "public.test", None),
    (False, "public.test", "http://public.test"),
    (False, "public.test", "https://public.test"),
    *((True, host, f"http://{host}") for host in
      ("localhost:8081", "127.0.0.1:8081", "127.2.3.4:8081", "[::1]:8081", "app.localhost")),
])
def test_write_origin_policy(client, monkeypatch, secure, host, origin):
    monkeypatch.setattr(main, "_ALLOWED_HOSTS", {"public.test"})
    monkeypatch.setattr(auth_router, "cookie_secure", secure)
    headers = {"Host": host}
    if origin:
        headers["Origin"] = origin
    response = client.post("/api/auth/register", headers=headers,
                           json={"username": "member", "password": PASSWORD})
    if host == "app.localhost":
        assert_account_error(response, 403, "cross_site")
    else:
        assert response.status_code == 200, response.text


def test_A26_empty_database_boolean_and_startup_log(client, monkeypatch, caplog):
    boot = DatabaseManager(f"sqlite+aiosqlite:///{client.db_path}")
    monkeypatch.setattr(main, "db_manager", boot)

    async def startup():
        await main.init_database_on_startup()
        await boot.close()

    asyncio.run(startup())
    assert "no_administrator_yet" in caplog.text
    config = client.get("/api/config")
    assert config.headers["cache-control"] == "no-store"
    assert config.json()["first_registration"] is True
    assert register(client, "owner").status_code == 200
    assert client.get("/api/config").json()["first_registration"] is False
    caplog.clear()
    asyncio.run(startup())
    assert "no_administrator_yet" not in caplog.text


def test_recovery_lock_survives_removal_of_temporary_socket_directory(tmp_path):
    path = tmp_path / "accounts.db"
    with recovery_socket(path) as (socket_path, owns_lock):
        assert owns_lock
        assert (tmp_path / "accounts.db.lock").is_file()
        socket_path.parent.rmdir()
        try:
            with recovery_socket(path) as (_, owns_second_lock):
                assert not owns_second_lock
        finally:
            socket_path.parent.rmdir()


def test_A27_terminal_command_uses_running_server_and_recovers_exact_account(logged_in, tmp_path, caplog):
    assert register(logged_in, "member").status_code == 200
    with other_browser() as target:
        assert login(target, "member").status_code == 200
        public_id = public_id_for(logged_in, "member")
        home = Path(llm_registry._registry.login_root) / public_id
        home.mkdir(parents=True)
        (home / "login-file").touch()
        with closing(sqlite3.connect(logged_in.db_path)) as db, db:
            db.execute("UPDATE users SET role = 'user', status = 'disabled'")
        assert target.get(ME).status_code == 401

        async def run_command():
            listener = await RecoveryListener.start(logged_in.db_path)
            try:
                process = await asyncio.create_subprocess_exec(
                    sys.executable, "-c",
                    "import sys; from pathlib import Path; import manage_users as cli; "
                    "cli.reset_admin.__defaults__ = (Path(sys.argv.pop(1)),); raise SystemExit(cli.main())",
                    str(logged_in.db_path), "reset-admin", "--", "member",
                    cwd=tmp_path, env={**os.environ, "PYTHONPATH": str(Path(main.__file__).parent)},
                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                )
                out, err = await asyncio.wait_for(process.communicate(), timeout=10)
                assert process.returncode == 0 and not err, err
                return out.decode().strip()
            finally:
                await listener.stop_accepting()
                listener.release()

        with caplog.at_level("INFO", logger="auth_router"):
            phrase = asyncio.run(run_command())
        assert f"actor=server_operator user={public_id[:8]}" in caplog.text
        assert phrase and phrase not in caplog.text and public_id not in caplog.text
        assert not home.exists()
        assert_account_error(login(target, "member"), 401, "invalid_credentials")
        recovered = login(target, "member", phrase).json()
        assert (recovered["role"], recovered["status"], recovered["password_setup_required"]) == ("admin", "active", True)
        assert target.post("/api/auth/password", json={"password": "new-password"}).status_code == 200
        assert accounts(target)["member"]["role"] == "admin"


def test_A27_offline_recovery_cli_requires_exact_stored_name(logged_in, tmp_path):
    app = tmp_path / "offline-app"
    data = app / "data"
    data.mkdir(parents=True)
    root = Path(__file__).resolve().parent.parent
    for source in root.glob("*.py"):
        shutil.copyfile(source, app / source.name)
    shutil.copytree(root / "llm_mouths", app / "llm_mouths",
                    ignore=shutil.ignore_patterns("__pycache__"))
    database_path = data / "mobile_app.db"
    with closing(sqlite3.connect(logged_in.db_path)) as source, closing(sqlite3.connect(database_path)) as db:
        source.backup(db)
    env = {**os.environ, "LLM_LOGIN_ROOT": str(tmp_path / "offline-homes")}
    command = [sys.executable, "manage_users.py", "reset-admin", "--"]
    absent = subprocess.run(command + ["ALICE"], cwd=app, env=env, capture_output=True, text=True, timeout=10)
    assert absent.returncode == 1
    assert not absent.stdout
    assert "User not found." in absent.stderr
    recovered = subprocess.run(command + ["alice"], cwd=app, env=env, capture_output=True, text=True, timeout=10)
    assert recovered.returncode == 0
    phrase = recovered.stdout.strip()
    assert phrase and phrase not in recovered.stderr
    with closing(sqlite3.connect(database_path)) as db:
        password, digest = db.execute("SELECT password_hash, passphrase_hash FROM users").fetchone()
        assert password == "" and CryptoUtils.verify_password(phrase, digest)
        assert db.execute("SELECT COUNT(*) FROM sessions").fetchone() == (0,)
        assert db.execute("SELECT COUNT(*) FROM login_devices").fetchone() == (0,)
