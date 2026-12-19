"""Open a database created before login lanes existed."""

import asyncio
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta
from os import urandom

import auth_router
import profiles_router
from database import CryptoUtils, DatabaseManager
from test_user_registration import PASSWORD, login, other_browser


OLD_SCHEMA = """
CREATE TABLE users (
	id INTEGER NOT NULL,
	public_id VARCHAR(32),
	llm_choice VARCHAR(64),
	username VARCHAR(255) NOT NULL,
	username_normalized TEXT,
	password_reset_pending BOOLEAN DEFAULT '0' NOT NULL,
	password_hash VARCHAR(255) NOT NULL,
	created_at DATETIME,
	role VARCHAR(16) DEFAULT 'user' NOT NULL,
	status VARCHAR(16) DEFAULT 'active' NOT NULL,
	passphrase_hash VARCHAR(255),
	passphrase_expires_at DATETIME,
	PRIMARY KEY (id)
);
CREATE UNIQUE INDEX ix_users_username ON users (username);
CREATE INDEX ix_users_username_normalized ON users (username_normalized);
CREATE UNIQUE INDEX ix_users_public_id ON users (public_id);
CREATE TABLE login_failures (
	"key" BLOB NOT NULL,
	count INTEGER NOT NULL,
	expires_at DATETIME NOT NULL,
	PRIMARY KEY ("key")
);
CREATE INDEX ix_login_failures_expires_at ON login_failures (expires_at);
CREATE TABLE login_devices (
	token_hash BLOB NOT NULL,
	user_id INTEGER NOT NULL,
	expires_at DATETIME NOT NULL,
	PRIMARY KEY (token_hash),
	FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE
);
CREATE INDEX ix_login_devices_expires_at ON login_devices (expires_at);
CREATE INDEX ix_login_devices_user_id ON login_devices (user_id);
CREATE TABLE llm_login_history (
	public_id VARCHAR(32) NOT NULL,
	mouth_id VARCHAR(64) NOT NULL,
	PRIMARY KEY (public_id, mouth_id),
	FOREIGN KEY(public_id) REFERENCES users (public_id) ON DELETE CASCADE
);
CREATE TABLE llm_model_choices (
	public_id VARCHAR(32) NOT NULL,
	mouth_id VARCHAR(64) NOT NULL,
	model TEXT NOT NULL,
	PRIMARY KEY (public_id, mouth_id),
	FOREIGN KEY(public_id) REFERENCES users (public_id) ON DELETE CASCADE
);
CREATE TABLE profiles (
	id INTEGER NOT NULL,
	user_id INTEGER NOT NULL,
	name VARCHAR(255) NOT NULL,
	server_url VARCHAR(512) NOT NULL,
	api_key_encrypted TEXT NOT NULL,
	display_order INTEGER,
	created_at DATETIME,
	PRIMARY KEY (id),
	FOREIGN KEY(user_id) REFERENCES users (id)
);
CREATE TABLE sessions (
	id INTEGER NOT NULL,
	user_id INTEGER NOT NULL,
	token BLOB NOT NULL,
	expires_at DATETIME NOT NULL,
	created_at DATETIME,
	active_profile_id INTEGER,
	PRIMARY KEY (id),
	FOREIGN KEY(user_id) REFERENCES users (id),
	FOREIGN KEY(active_profile_id) REFERENCES profiles (id) ON DELETE SET NULL
);
CREATE UNIQUE INDEX ix_sessions_token ON sessions (token);
"""


def test_k8_upgrade_keeps_existing_login_data_and_connections(client, tmp_path, monkeypatch):
    db_path = tmp_path / "previous-version.db"
    device, session = (urandom(32).hex() for _ in range(2))
    device_hash = CryptoUtils.hash_session_token(device)
    session_hash = CryptoUtils.hash_session_token(session)
    password_hash = CryptoUtils.hash_password(PASSWORD)
    crypto = auth_router.crypto_utils
    encrypted = crypto.encrypt_api_key("stored-test-key")
    expires = datetime.utcnow() + timedelta(minutes=1)
    old_key = urandom(32)
    tables = ("users", "login_devices", "sessions", "profiles", "login_failures")

    with closing(sqlite3.connect(db_path)) as db, db:
        db.executescript(OLD_SCHEMA)
        db.execute(
            "INSERT INTO users (id, public_id, username, username_normalized, password_hash) VALUES (1, ?, ?, ?, ?)",
            (urandom(16).hex(), "member", "member", password_hash),
        )
        db.execute("INSERT INTO login_devices VALUES (?, 1, ?)", (device_hash, expires))
        db.execute(
            "INSERT INTO profiles (id, user_id, name, server_url, api_key_encrypted, display_order) "
            "VALUES (1, 1, ?, ?, ?, 0)",
            ("Existing connection", "https://elab.example.org", encrypted),
        )
        db.execute(
            "INSERT INTO sessions (id, user_id, token, expires_at, active_profile_id) VALUES (1, 1, ?, ?, 1)",
            (session_hash, expires),
        )
        db.execute("INSERT INTO login_failures VALUES (?, 3, ?)", (old_key, expires))
        before = [db.execute(f"SELECT * FROM {table}").fetchall() for table in tables]
        assert all(len(rows) == 1 for rows in before)

    upgraded = DatabaseManager(f"sqlite+aiosqlite:///{db_path}")
    try:
        asyncio.run(upgraded.init_db())
        with closing(sqlite3.connect(db_path)) as db:
            assert [db.execute(f"SELECT * FROM {table}").fetchall() for table in tables] == before

        monkeypatch.setattr(auth_router, "db_manager", upgraded)
        monkeypatch.setattr(profiles_router, "db_manager", upgraded)

        async def unexpected():
            raise AssertionError("The existing remembered device used the anonymous queue")

        monkeypatch.setattr(auth_router.login_hash_gate, "acquire", unexpected)
        with other_browser() as remembered, other_browser() as signed_in:
            remembered.cookies.set(auth_router.DEVICE_COOKIE_NAME, device)
            assert login(remembered, "member").status_code == 200

            signed_in.cookies.set(auth_router.SESSION_COOKIE_NAME, session)
            assert signed_in.get("/api/auth/me").status_code == 200
            profiles = signed_in.get("/api/profiles")
            assert profiles.status_code == 200
            assert profiles.json() == [{
                "id": 1, "name": "Existing connection", "server_url": "https://elab.example.org", "display_order": 0,
            }]
    finally:
        asyncio.run(upgraded.close())
