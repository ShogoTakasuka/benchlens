"""Cryptographic utilities: KDF salt handling and API-key encryption."""

import pytest
from cryptography.fernet import Fernet, InvalidToken

from database import (
    CryptoUtils,
    get_encryption_key,
    get_legacy_encryption_key,
    load_or_create_salt,
)

SECRET = "unit-test-secret"


def test_salt_is_created_once_and_reused(tmp_path):
    path = tmp_path / "salt.bin"
    first = load_or_create_salt(path)
    second = load_or_create_salt(path)
    assert first == second
    assert len(first) == 16


def test_salt_file_is_owner_only(tmp_path):
    path = tmp_path / "salt.bin"
    load_or_create_salt(path)
    assert path.stat().st_mode & 0o777 == 0o600


def test_different_salt_yields_different_key(tmp_path):
    salt_a = load_or_create_salt(tmp_path / "a.bin")
    salt_b = load_or_create_salt(tmp_path / "b.bin")
    assert get_encryption_key(SECRET, salt_a) != get_encryption_key(SECRET, salt_b)


def test_api_key_roundtrip(tmp_path):
    salt = load_or_create_salt(tmp_path / "salt.bin")
    crypto = CryptoUtils(get_encryption_key(SECRET, salt))
    encrypted = crypto.encrypt_api_key("my-elabftw-api-key")
    assert encrypted != "my-elabftw-api-key"
    assert crypto.decrypt_api_key(encrypted) == "my-elabftw-api-key"


def test_legacy_encrypted_value_still_decrypts(tmp_path):
    """Values stored by pre-release deployments (deterministic salt) survive."""
    legacy_key = get_legacy_encryption_key(SECRET)
    legacy_encrypted = CryptoUtils(legacy_key).encrypt_api_key("old-stored-key")

    salt = load_or_create_salt(tmp_path / "salt.bin")
    crypto = CryptoUtils(get_encryption_key(SECRET, salt), legacy_key=legacy_key)
    assert crypto.decrypt_api_key(legacy_encrypted) == "old-stored-key"


def test_new_values_use_the_new_key(tmp_path):
    """Fresh encryptions must NOT be readable with the legacy key alone."""
    legacy_key = get_legacy_encryption_key(SECRET)
    salt = load_or_create_salt(tmp_path / "salt.bin")
    crypto = CryptoUtils(get_encryption_key(SECRET, salt), legacy_key=legacy_key)
    encrypted = crypto.encrypt_api_key("fresh-key")
    with pytest.raises(InvalidToken):
        Fernet(legacy_key).decrypt(encrypted.encode())


def test_password_hash_and_verify():
    hashed = CryptoUtils.hash_password("secret123")
    assert hashed != "secret123"
    assert CryptoUtils.verify_password("secret123", hashed)
    assert not CryptoUtils.verify_password("wrong", hashed)
    assert not CryptoUtils.verify_password("secret123", "not-a-valid-hash")


def test_migration_adds_active_profile_column_to_legacy_db(tmp_path):
    """Databases created before active_profile_id existed are upgraded on init."""
    import asyncio
    import sqlite3
    from sqlalchemy import inspect
    from database import DatabaseManager

    db_path = tmp_path / "legacy.db"
    # Simulate the pre-release schema (sessions without active_profile_id).
    conn = sqlite3.connect(db_path)
    conn.executescript("""
        CREATE TABLE users (id INTEGER PRIMARY KEY, username VARCHAR(255) NOT NULL,
            password_hash VARCHAR(255) NOT NULL, created_at DATETIME);
        INSERT INTO users (username, password_hash) VALUES ('existing-user', 'unused-hash');
        CREATE TABLE profiles (id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL,
            name VARCHAR(255) NOT NULL, server_url VARCHAR(512) NOT NULL,
            api_key_encrypted TEXT NOT NULL, display_order INTEGER, created_at DATETIME);
        CREATE TABLE sessions (id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL,
            token VARCHAR(255) NOT NULL, expires_at DATETIME NOT NULL, created_at DATETIME);
    """)
    conn.commit()
    conn.close()

    manager = DatabaseManager(f"sqlite+aiosqlite:///{db_path}")

    async def run():
        await manager.init_db()
        await manager.init_db()  # idempotent second run
        async with manager.engine.connect() as c:
            cols = await c.run_sync(lambda sc: {x["name"] for x in inspect(sc).get_columns("sessions")})
        await manager.close()
        return cols

    cols = asyncio.run(run())
    assert "active_profile_id" in cols
    with sqlite3.connect(db_path) as conn:
        public_id, = conn.execute("SELECT public_id FROM users").fetchone()
        assert len(public_id) == 32
