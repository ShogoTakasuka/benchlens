"""Registration policy, migration, and the user-management API."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta
from hashlib import sha256
from pathlib import Path
import sqlite3
from threading import Barrier, Event

from fastapi.testclient import TestClient
from llm_mouths import Chunk
import pytest

import auth_router
from auth_router import RegistrationSettings
from database import CryptoUtils, DatabaseManager
import llm_registry
import main
from test_config import import_main
from test_llm import WORK
from test_llm_cli import cli, start, state
from test_llm_registry import public_id_for


USERS = "/api/admin/users"
ME = "/api/auth/me"
PASSWORD = "test-password"
LLM_ROUTES = [
    ("GET", "/api/llm/status", None),
    ("GET", "/api/llm/choices", None),
    ("PUT", "/api/llm/choice", {"id": "ollama"}),
    ("PUT", "/api/llm/model", {"mouth_id": "ollama", "model": None}),
    ("GET", "/api/llm/login/state?mouth_id=ollama", None),
    ("POST", "/api/llm/login/start", {"mouth_id": "ollama"}),
    ("POST", "/api/llm/login/finish", {"handle": "unavailable"}),
    ("GET", "/api/llm/login/result?handle=unavailable", None),
    ("POST", "/api/llm/login/cancel", {"handle": "unavailable"}),
    ("POST", "/api/llm/ask", {"question": "question"}),
    ("POST", "/api/llm/extract", {"images": []}),
]


@pytest.fixture
def registration_policy(client, monkeypatch):
    monkeypatch.setattr(auth_router, "registration_settings", RegistrationSettings())


def register(client, username):
    return client.post("/api/auth/register", json={"username": username, "password": PASSWORD})


def login(client, username, password=PASSWORD):
    return client.post("/api/auth/login", json={"username": username, "password": password})


def create(client, username="invited"):
    return client.post(USERS, json={"username": username})


def accounts(client):
    response = client.get(USERS)
    assert response.status_code == 200, response.text
    return {row["username"]: row for row in response.json()["users"]}


def action(client, user, name):
    return client.post(f"{USERS}/{user['id']}/{name}")


def other_browser():
    return closing(TestClient(main.app, base_url="https://testserver"))


def assert_llm_refused(client, status):
    for method, route, payload in LLM_ROUTES:
        assert client.request(method, route, json=payload).status_code == status, route


@pytest.mark.parametrize("name", ["SELF_REGISTER", "ADMIN_VALIDATE", "ADMINS_CREATE_USERS"])
@pytest.mark.parametrize("value", ["1", "yes", "", "False", "invalid-private-value"])
def test_A01_invalid_setting_stops_startup(tmp_path, name, value):
    result = import_main(tmp_path, **{name: value})
    assert result.returncode == 1
    en, ja = result.stderr.strip().splitlines()
    assert f"Correction: Set {name} to true or false." in en
    assert f"直し方: {name} を true または false にしてください。" in ja
    assert "Traceback" not in result.stderr and "invalid-private-value" not in result.stderr


def test_A01_default_registration_settings(registration_policy, client, monkeypatch):
    for name in ("SELF_REGISTER", "ADMIN_VALIDATE", "ADMINS_CREATE_USERS"):
        monkeypatch.delenv(name, raising=False)
    settings = main.Settings(_env_file=None)
    assert settings.self_register is settings.admin_validate is settings.admins_create_users is True
    config = client.get("/api/config").json()
    assert config == {"preset_servers": [], "self_register": True, "registration_pending": False, "first_registration": True}
    assert register(client, "owner").json()["status"] == "active"
    assert client.get("/api/config").json() == {**config, "registration_pending": True, "first_registration": False}
    assert register(client, "waiting").json()["status"] == "pending"
    assert login(client, "owner").status_code == 200
    assert create(client).status_code == 201


@pytest.mark.parametrize("value", ["", "0", "-1", "true", "1.0", "invalid-private-value"])
def test_A28_invalid_pending_limit_stops_startup(tmp_path, value):
    result = import_main(tmp_path, MAX_PENDING_USERS=value)
    assert result.returncode == 1
    en, ja = result.stderr.strip().splitlines()
    assert "Set MAX_PENDING_USERS to an integer of at least 1." in en
    assert "MAX_PENDING_USERS を 1 以上の整数にしてください。" in ja
    assert "invalid-private-value" not in result.stderr


def test_A28_pending_cap_blocks_before_bcrypt_and_clears_after_approval(logged_in, monkeypatch):
    monkeypatch.delenv("MAX_PENDING_USERS", raising=False)
    assert main.Settings(_env_file=None).max_pending_users == 100
    monkeypatch.setenv("MAX_PENDING_USERS", "1")
    limit = main.Settings(_env_file=None).max_pending_users
    monkeypatch.setattr(auth_router, "registration_settings", RegistrationSettings(max_pending_users=limit))

    assert logged_in.get(USERS).json()["pending_limit_reached"] is False
    assert register(logged_in, "waiting").json()["status"] == "pending"
    assert logged_in.get(USERS).json()["pending_limit_reached"] is True
    with monkeypatch.context() as blocked:
        def unexpected_hash(*_):
            pytest.fail("Registration at the cap reached bcrypt")

        blocked.setattr(CryptoUtils, "hash_password", staticmethod(unexpected_hash))
        response = register(logged_in, "refused")
        assert_account_error(response, 429, "retry_later", message="registration_limit")
        assert "pending registration limit" in response.json()["detail"]["en"]
        assert "確認待ちの登録が上限" in response.json()["detail"]["ja"]

    assert action(logged_in, accounts(logged_in)["waiting"], "approve").status_code == 200
    assert logged_in.get(USERS).json()["pending_limit_reached"] is False
    assert register(logged_in, "next").json()["status"] == "pending"
    monkeypatch.setattr(auth_router, "registration_settings", RegistrationSettings(
        admin_validate=False, max_pending_users=limit,
    ))
    assert logged_in.get(USERS).json()["pending_limit_reached"] is False
    assert register(logged_in, "immediate").json()["status"] == "active"


def test_A28_concurrent_registrations_cannot_exceed_pending_cap(logged_in, monkeypatch):
    monkeypatch.setattr(auth_router, "registration_settings", RegistrationSettings(max_pending_users=1))
    both_hashing = Barrier(2, timeout=10)
    hash_password = CryptoUtils.hash_password

    def synchronized_hash(password):
        both_hashing.wait()
        return hash_password(password)

    monkeypatch.setattr(CryptoUtils, "hash_password", staticmethod(synchronized_hash))
    with other_browser() as first, other_browser() as second, ThreadPoolExecutor(2) as pool:
        incoming = [
            pool.submit(register, first, "first-pending"),
            pool.submit(register, second, "second-pending"),
        ]
        assert sorted(request.result().status_code for request in incoming) == [200, 429]
    assert sum(user["status"] == "pending" for user in accounts(logged_in).values()) == 1


@pytest.mark.parametrize("field", ["self_register", "admin_validate", "admins_create_users"])
def test_A01_A02_A03_A04_A05_A06_each_registration_setting_can_be_disabled(registration_policy, client, monkeypatch, field):
    for name in ("SELF_REGISTER", "ADMIN_VALIDATE", "ADMINS_CREATE_USERS"):
        monkeypatch.setenv(name, "false" if name.lower() == field else "true")
    settings = main.Settings(_env_file=None)
    assert getattr(settings, field) is False
    settings_for_test = RegistrationSettings(settings.self_register, settings.admin_validate, settings.admins_create_users)
    monkeypatch.setattr(auth_router, "registration_settings", settings_for_test)
    if field == "self_register":
        monkeypatch.setattr(auth_router, "registration_settings", RegistrationSettings())
    assert register(client, "owner").json()["status"] == "active"
    assert login(client, "owner").json()["role"] == "admin"
    monkeypatch.setattr(auth_router, "registration_settings", settings_for_test)
    config = client.get("/api/config").json()
    assert config["self_register"] is (field != "self_register")
    assert config["registration_pending"] is (field == "admins_create_users")
    response = register(client, "another")
    if field == "self_register":
        assert_account_error(response, 403, "registration_closed")
    else:
        assert response.status_code == 200
        assert response.json()["status"] == ("active" if field == "admin_validate" else "pending")
    assert client.get(USERS).json()["admins_create_users"] is (field != "admins_create_users")
    response = create(client)
    if field == "admins_create_users":
        assert_account_error(response, 403, "creation_closed")
    else:
        assert response.status_code == 201
    if field != "self_register":
        assert accounts(client)["another"]["role"] == "user"


def test_A14_startup_migrates_main_database_once(tmp_path, monkeypatch):
    db_path = tmp_path / "before.db"
    with closing(sqlite3.connect(db_path)) as conn:
        conn.executescript("""
            CREATE TABLE users (
                id INTEGER PRIMARY KEY, public_id VARCHAR(32), llm_choice VARCHAR(64),
                username VARCHAR(255) NOT NULL, password_hash VARCHAR(255) NOT NULL, created_at DATETIME
            );
            CREATE UNIQUE INDEX ix_users_public_id ON users(public_id);
            CREATE UNIQUE INDEX ix_users_username ON users(username);
            INSERT INTO users VALUES (8, 'second-public-id', NULL, 'second', 'hash2', '2026-12-02');
            INSERT INTO users VALUES (3, 'first-public-id', 'ollama', 'first', 'hash1', '2026-12-01');
            CREATE TABLE profiles (
                id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id),
                name VARCHAR(255) NOT NULL, server_url VARCHAR(512) NOT NULL,
                api_key_encrypted TEXT NOT NULL, display_order INTEGER, created_at DATETIME
            );
            CREATE TABLE sessions (
                id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id),
                token VARCHAR(255) NOT NULL UNIQUE, expires_at DATETIME NOT NULL, created_at DATETIME,
                active_profile_id INTEGER REFERENCES profiles(id) ON DELETE SET NULL
            );
            CREATE TABLE llm_model_choices (
                public_id VARCHAR(32) REFERENCES users(public_id) ON DELETE CASCADE,
                mouth_id VARCHAR(64), model TEXT NOT NULL, PRIMARY KEY (public_id, mouth_id)
            );
            INSERT INTO profiles VALUES (1, 3, 'Lab', 'https://elab.example.org', 'encrypted', 0, '2026-12-01');
            INSERT INTO sessions VALUES (1, 3, 'previous-token', '2099-01-01', '2026-12-03', 1);
            INSERT INTO llm_model_choices VALUES ('first-public-id', 'ollama', 'local-model');
        """)

    async def startup():
        manager = DatabaseManager(f"sqlite+aiosqlite:///{db_path}")
        await manager.init_db()
        await manager.close()

    asyncio.run(startup())
    monkeypatch.setattr(auth_router, "db_manager", DatabaseManager(f"sqlite+aiosqlite:///{db_path}"))
    try:
        with other_browser() as browser:
            browser.cookies.set("session_id", "previous-token")
            assert browser.get(ME).json()["username"] == "first"
            browser.cookies.set("session_id", sha256(b"previous-token").hexdigest())
            assert browser.get(ME).status_code == 401
    finally:
        asyncio.run(auth_router.db_manager.close())
    with closing(sqlite3.connect(db_path)) as conn:
        assert conn.execute("""
            SELECT id, role, status, password_hash, llm_choice, passphrase_hash, passphrase_expires_at
            FROM users ORDER BY id
        """).fetchall() == [
            (3, "admin", "active", "hash1", "ollama", None, None),
            (8, "user", "active", "hash2", None, None, None),
        ]
        conn.execute("UPDATE users SET role = 'user', status = 'disabled' WHERE id = 3")
        conn.execute("UPDATE users SET role = 'admin' WHERE id = 8")
        conn.commit()
    asyncio.run(startup())
    with closing(sqlite3.connect(db_path)) as conn:
        assert conn.execute("SELECT role, status FROM users ORDER BY id").fetchall() == [
            ("user", "disabled"), ("admin", "active"),
        ]
        assert conn.execute("SELECT api_key_encrypted FROM profiles").fetchall() == [("encrypted",)]
        assert conn.execute("SELECT token, active_profile_id FROM sessions").fetchall() == [(sha256(b"previous-token").digest(), 1)]
        assert conn.execute("SELECT model FROM llm_model_choices").fetchall() == [("local-model",)]


def test_A04_A05_A06_empty_database_first_registration_is_the_only_admin(registration_policy, client):
    with ThreadPoolExecutor(max_workers=2) as workers, other_browser() as other:
        first = workers.submit(register, client, "first")
        second = workers.submit(register, other, "second")
        results = {first.result().json()["status"]: "first", second.result().json()["status"]: "second"}
    assert set(results) == {"active", "pending"}
    assert login(client, results["active"]).json()["role"] == "admin"
    assert accounts(client)[results["pending"]]["role"] == "user"


def test_A07_A16_pending_user_has_no_session_or_llm_access_until_approved(registration_policy, logged_in):
    with other_browser() as other:
        response = register(other, "waiting")
        assert response.json()["status"] == "pending"
        assert "set-cookie" not in response.headers
        response = login(other, "waiting")
        assert response.status_code == 403
        assert response.json()["detail"] == {
            "code": "pending",
            "en": "Waiting for an administrator to approve your account.",
            "ja": "管理する人の確認を待っています。",
        }
        assert logged_in.get(ME).json()["pending_count"] == 1
        row = accounts(logged_in)["waiting"]
        # Simulate a stale cookie even if a pending row somehow has a session.
        with closing(sqlite3.connect(logged_in.db_path)) as conn:
            conn.execute("INSERT INTO sessions(user_id, token, expires_at) VALUES (?, ?, ?)", (
                row["id"], sha256(b"stale").digest(), datetime.utcnow() + timedelta(hours=1),
            ))
            conn.commit()
        other.cookies.set("session_id", "stale")
        assert other.get("/api/profiles").status_code == 401
        assert_llm_refused(other, 401)
        assert action(logged_in, row, "approve").status_code == 200
        assert logged_in.get(ME).json()["pending_count"] == 0
        other.cookies.clear()
        assert login(other, "waiting").status_code == 200
        assert other.get("/api/profiles").json() == []


def test_A04_A08_A16_A17_disable_revokes_sessions_cancels_login_and_preserves_llm_store(registration_policy, logged_in, cli):
    make, _ = cli
    root, *_ = make("claude")
    with other_browser() as target, other_browser() as second_session:
        register(target, "member")
        row = accounts(logged_in)["member"]
        assert action(logged_in, row, "approve").status_code == 200
        assert login(target, "member").status_code == login(second_session, "member").status_code == 200
        handle = start(target, "claude").json()["handle"]
        home = root / public_id_for(logged_in, "member") / "claude"
        stored = home / "logged-in"
        stored.touch()
        assert action(logged_in, row, "disable").status_code == 200
        assert handle not in llm_registry._login_tokens and stored.exists()
        response = login(target, "member")
        assert response.status_code == 403
        assert response.json()["detail"] == {
            "code": "disabled",
            "en": "This account has been disabled. Contact an administrator.",
            "ja": "このアカウントは使えなくなっています。管理する人に連絡してください。",
        }
        assert target.get(ME).status_code == second_session.get(ME).status_code == 401
        assert_llm_refused(target, 401)
        assert action(logged_in, row, "enable").status_code == 200
        assert second_session.get(ME).status_code == 401
        assert login(target, "member").status_code == 200
        assert state(target, "claude").json()["status"] == "logged_in"
        assert stored.exists()


def assert_account_error(response, status, code, *, message=None):
    assert response.status_code == status, response.text
    en, ja = auth_router.ACCOUNT_MESSAGE_VARIANTS[message] if message else auth_router.ACCOUNT_MESSAGES[code]
    assert response.json()["detail"] == {"code": code, "en": en, "ja": ja}


def test_A12_last_active_admin_cannot_be_removed(registration_policy, logged_in):
    owner = accounts(logged_in)["alice"]
    for response in (
        action(logged_in, owner, "make-user"),
        action(logged_in, owner, "disable"),
        logged_in.request("DELETE", ME, json={"password": "secret123456"}),
    ):
        assert_account_error(response, 409, "last_admin")
    assert logged_in.get(ME).json()["role"] == "admin"


def test_A11_A17_reject_only_pending_accounts_and_remove_their_login_store(registration_policy, logged_in):
    owner = accounts(logged_in)["alice"]
    assert_account_error(action(logged_in, owner, "reject"), 409, "invalid_action")

    register(logged_in, "waiting")
    user = accounts(logged_in)["waiting"]
    public_id = public_id_for(logged_in, "waiting")
    home = Path(llm_registry._registry.login_root) / public_id
    home.mkdir(parents=True)
    response = action(logged_in, user, "reject")
    assert response.status_code == 204 and not response.content
    assert not home.exists()
    assert "waiting" not in accounts(logged_in)
    assert_account_error(action(logged_in, user, "reject"), 404, "missing_user")

    register(logged_in, "member")
    member = accounts(logged_in)["member"]
    assert action(logged_in, member, "approve").status_code == 200
    assert_account_error(action(logged_in, member, "reject"), 409, "invalid_action")
    assert action(logged_in, member, "disable").status_code == 200
    assert_account_error(action(logged_in, member, "reject"), 409, "invalid_action")


def test_admin_delete_endpoint_is_absent(registration_policy, logged_in):
    owner = accounts(logged_in)["alice"]
    assert logged_in.delete(f"{USERS}/{owner['id']}").status_code == 405
    assert logged_in.get(ME).status_code == 200


def test_A12_concurrent_admin_demotions_leave_one_active_admin(registration_policy, logged_in):
    with other_browser() as other:
        register(other, "member")
        first = accounts(logged_in)["alice"]
        second = accounts(logged_in)["member"]
        assert action(logged_in, second, "approve").status_code == 200
        assert action(logged_in, second, "make-admin").status_code == 200
        assert login(other, "member").status_code == 200
        with ThreadPoolExecutor(max_workers=2) as workers:
            results = [
                workers.submit(action, browser, account, "make-user")
                for browser, account in [(logged_in, first), (other, second)]
            ]
        assert sorted(result.result().status_code for result in results) == [200, 409]


def test_A12_concurrent_self_deletions_keep_the_last_admin_and_their_llm_logins(registration_policy, logged_in, monkeypatch):
    with other_browser() as other:
        register(other, "member")
        member = accounts(logged_in)["member"]
        assert action(logged_in, member, "approve").status_code == 200
        assert action(logged_in, member, "make-admin").status_code == 200
        assert login(other, "member").status_code == 200
        entered, release = Event(), Event()
        survivor_home = Path(llm_registry._registry.login_root) / public_id_for(logged_in, "member")
        survivor_home.mkdir(parents=True)
        purge = llm_registry.purge_user

        def pause_purge(public_id):
            entered.set()
            assert release.wait(10)
            purge(public_id)

        monkeypatch.setattr(llm_registry, "purge_user", pause_purge)
        with ThreadPoolExecutor(max_workers=1) as workers:
            deletion = workers.submit(logged_in.request, "DELETE", ME, json={"password": "secret123456"})
            try:
                assert entered.wait(5)
                assert accounts(other)["alice"]["status"] == "disabled"
                assert_account_error(other.request("DELETE", ME, json={"password": PASSWORD}), 409, "last_admin")
                assert survivor_home.is_dir()
                # A second tab can log out while the accepted deletion is cleaning up.
                assert logged_in.post("/api/auth/logout").status_code == 200
            finally:
                release.set()
            assert deletion.result(timeout=5).status_code == 200
        assert "alice" not in accounts(other)
        assert other.get(ME).json()["role"] == "admin"


@pytest.mark.parametrize("status", ["active", "pending"])
def test_account_deletion_restores_status_when_cleanup_fails(registration_policy, logged_in, monkeypatch, status):
    with other_browser() as target:
        register(target, "member")
        member = accounts(logged_in)["member"]
        if status == "active":
            assert action(logged_in, member, "approve").status_code == 200
            assert login(target, "member").status_code == 200

        observed_statuses = []

        def fail_purge(_public_id):
            observed_statuses.append(accounts(logged_in)["member"]["status"])
            raise OSError

        monkeypatch.setattr(llm_registry, "purge_user", fail_purge)
        if status == "active":
            response = target.request("DELETE", ME, json={"password": PASSWORD})
            assert target.get(ME).status_code == 200
        else:
            response = action(logged_in, member, "reject")
        assert response.status_code == 500
        assert observed_statuses == ["disabled"]
        assert accounts(logged_in)["member"]["status"] == status


@pytest.mark.parametrize("operation", ["disable", "delete", "reset"])
def test_A17_A20_account_change_cancels_and_waits_for_running_ai(registration_policy, logged_in, cli, monkeypatch, operation):
    make, _ = cli
    root, *_ = make("claude")
    entered, cancelling, release = Event(), Event(), Event()
    with other_browser() as target:
        register(target, "member")
        member = accounts(logged_in)["member"]
        assert action(logged_in, member, "approve").status_code == 200
        assert login(target, "member").status_code == 200
        public_id = public_id_for(logged_in, "member")
        home = root / public_id / "claude"
        home.mkdir(parents=True)
        stored = home / "logged-in"
        stored.touch()

        def slow_chat(request, cancel, *, user):
            cancel.register(cancelling.set)
            entered.set()
            assert release.wait(10)
            yield Chunk("error", code="backend_error")

        monkeypatch.setattr(llm_registry._registry.get("claude"), "stream", slow_chat)
        with ThreadPoolExecutor(max_workers=2) as workers:
            chat = workers.submit(target.post, WORK[0][0], json=WORK[0][1])
            try:
                assert entered.wait(5)
                if operation == "disable":
                    change = workers.submit(action, logged_in, member, "disable")
                elif operation == "reset":
                    change = workers.submit(action, logged_in, member, "reset-password")
                else:
                    change = workers.submit(target.request, "DELETE", ME, json={"password": PASSWORD})
                assert cancelling.wait(5)
                assert target.get(ME).status_code == 401
                assert not change.done()
                assert stored.exists()
            finally:
                release.set()
            chat.result(timeout=5)
            assert change.result(timeout=5).status_code == 200
        assert stored.exists() is (operation == "disable")


def test_A17_cancel_during_ai_preparation_returns_account_change_error(registration_policy, logged_in, monkeypatch):
    entered, cancelling, release = Event(), Event(), Event()
    cancel = llm_registry.Cancel()
    cancel.register(cancelling.set)
    monkeypatch.setattr(llm_registry, "Cancel", lambda: cancel)
    decode = llm_registry._decode_images

    def pause_preparation(images):
        entered.set()
        assert release.wait(10)
        return decode(images)

    monkeypatch.setattr(llm_registry, "_decode_images", pause_preparation)
    with other_browser() as target, ThreadPoolExecutor(max_workers=2) as workers:
        register(target, "member")
        member = accounts(logged_in)["member"]
        assert action(logged_in, member, "approve").status_code == 200
        assert login(target, "member").status_code == 200
        chat = workers.submit(target.post, WORK[0][0], json=WORK[0][1])
        try:
            assert entered.wait(5)
            change = workers.submit(action, logged_in, member, "disable")
            assert cancelling.wait(5)
        finally:
            release.set()
        response = chat.result(timeout=5)
        assert response.status_code == 409
        assert response.json()["code"] == llm_registry.ACCOUNT_DELETING
        assert change.result(timeout=5).status_code == 200


def test_A09_A13_A14_passphrase_single_use_and_password_gate(registration_policy, logged_in, caplog):
    with caplog.at_level("INFO", logger="auth_router"), other_browser() as other, other_browser() as replay:
        response = create(logged_in)
        assert response.status_code == 201 and response.headers["Cache-Control"] == "no-store"
        issued = response.json()
        phrase = issued["passphrase"]
        with closing(sqlite3.connect(logged_in.db_path)) as conn:
            stored_hash, expires_at = conn.execute(
                "SELECT passphrase_hash, passphrase_expires_at FROM users WHERE username='invited'"
            ).fetchone()
        assert CryptoUtils.verify_password(phrase, stored_hash) and stored_hash != phrase
        assert timedelta(hours=23, minutes=59) < datetime.fromisoformat(expires_at) - datetime.utcnow() <= timedelta(hours=24)
        assert phrase not in logged_in.get(USERS).text
        duplicate = create(logged_in)
        assert_account_error(duplicate, 400, "duplicate_user")
        assert phrase not in duplicate.text
        response = login(other, "invited", phrase)
        assert response.status_code == 200 and phrase not in response.text
        assert response.json()["password_setup_required"] is True
        assert login(replay, "invited", phrase).status_code == 401
        malformed = other.post("/api/auth/login", json={"username": "invited", "password": [phrase]})
        assert malformed.status_code == 422 and phrase not in malformed.text
        assert other.get(ME).json()["password_setup_required"] is True
        assert_account_error(other.get("/api/profiles"), 403, "password_required")
        assert other.get(USERS).status_code == 403
        assert other.request("DELETE", ME, json={"password": phrase}).status_code == 403
        assert_llm_refused(other, 403)
        response = other.post("/api/auth/password", json={"password": PASSWORD})
        assert response.status_code == 200 and response.json()["password_setup_required"] is False
        assert other.get("/api/profiles").status_code == 200
        assert other.get("/api/llm/choices").status_code == 200
        assert login(replay, "invited", PASSWORD).status_code == 200
        assert login(replay, "invited", phrase).status_code == 401
        assert action(logged_in, issued["user"], "passphrase").status_code == 409
        assert phrase not in caplog.text and PASSWORD not in caplog.text
        token = other.cookies.get("session_id")
        with closing(sqlite3.connect(logged_in.db_path)) as conn:
            password_hash, = conn.execute("SELECT password_hash FROM users WHERE username='invited'").fetchone()
            assert password_hash != PASSWORD and CryptoUtils.verify_password(PASSWORD, password_hash)
            assert (sha256(token.encode()).digest(),) in conn.execute("SELECT token FROM sessions").fetchall()
        assert token not in caplog.text
        public_id = public_id_for(logged_in, "invited")
        assert public_id not in caplog.text and "account_login user=" + public_id[:8] in caplog.text


def test_A13_passphrase_expires_at_24_hours_and_reissue_revokes_old_credentials(registration_policy, logged_in, monkeypatch):
    issued = create(logged_in).json()
    with closing(sqlite3.connect(logged_in.db_path)) as conn:
        expiry = conn.execute("SELECT passphrase_expires_at FROM users WHERE id=?", (issued["user"]["id"],)).fetchone()[0]

    class AtExpiry(datetime):
        @classmethod
        def utcnow(cls):
            return datetime.fromisoformat(expiry)

    with other_browser() as other, other_browser() as replay:
        with monkeypatch.context() as clock:
            clock.setattr(auth_router, "datetime", AtExpiry)
            assert login(other, "invited", issued["passphrase"]).status_code == 401
        fresh = action(logged_in, issued["user"], "passphrase").json()["passphrase"]
        newer = action(logged_in, issued["user"], "passphrase").json()["passphrase"]
        assert len({issued["passphrase"], fresh, newer}) == 3
        assert login(other, "invited", fresh).status_code == 401
        assert login(other, "invited", newer).status_code == 200
        assert login(replay, "invited", newer).status_code == 401
        assert action(logged_in, issued["user"], "passphrase").status_code == 200
        assert other.post("/api/auth/password", json={"password": PASSWORD}).status_code == 401


def test_A10_non_admin_and_unauthenticated_cannot_manage_users(registration_policy, logged_in):
    with other_browser() as member, other_browser() as anonymous:
        register(member, "member")
        row = accounts(logged_in)["member"]
        assert action(logged_in, row, "approve").status_code == 200
        assert login(member, "member").status_code == 200
        admin_id = accounts(logged_in)["alice"]["id"]
        assert_account_error(member.get(USERS), 403, "admin_required")
        for browser, status in [(member, 403), (anonymous, 401)]:
            assert browser.get(USERS).status_code == status
            assert create(browser).status_code == status
            for name in ["approve", "reject", "disable", "enable", "make-admin", "make-user", "passphrase", "reset-password"]:
                assert browser.post(f"{USERS}/{admin_id}/{name}").status_code == status


def test_A19_A20_A21_A22_A23_A24_A25_account_error_markers_have_bilingual_text():
    codes = {
        "pending", "disabled", "registration_closed", "creation_closed", "last_admin",
        "password_required", "admin_required", "invalid_action", "missing_user", "duplicate_user",
        "invalid_credentials", "invalid_input", "retry_later", "cross_site", "reset_failed",
    }
    assert auth_router.ACCOUNT_MESSAGES.keys() == codes
    for code in codes:
        detail = auth_router.account_error(403, code).detail
        assert set(detail) == {"code", "en", "ja"}
        assert detail["code"] == code
        assert detail["en"].strip() and detail["en"].isascii()
        assert detail["ja"].strip() and not detail["ja"].isascii()
