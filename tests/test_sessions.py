"""Session lifecycle beyond login/logout: a password change ends the other logins."""

from hashlib import sha256
import sqlite3
import pytest


def _session_tokens(client):
    with sqlite3.connect(client.db_path) as db:
        return {row[0] for row in db.execute("SELECT token FROM sessions")}


def test_password_change_revokes_every_other_session(logged_in):
    first = logged_in.cookies.get("session_id")
    # A second login of the same account: another device, or a stolen cookie
    # being used elsewhere. The client's jar now carries the second token.
    r = logged_in.post("/api/auth/login", json={"username": "alice", "password": "secret123456"})
    assert r.status_code == 200
    second = logged_in.cookies.get("session_id")
    assert first and second and first != second
    assert _session_tokens(logged_in) == {sha256(token.encode()).digest() for token in {first, second}}

    r = logged_in.patch("/api/auth/me", json={"password": "new-secret-456", "current_password": "secret123456"})
    assert r.status_code == 200, r.text

    # Only the session that changed the password survives, and it still works.
    assert _session_tokens(logged_in) == {sha256(token.encode()).digest() for token in {second}}
    assert logged_in.get("/api/auth/me").status_code == 200
    # The old cookie is dead.
    logged_in.cookies.set("session_id", first)
    assert logged_in.get("/api/auth/me").status_code == 401


def test_username_change_keeps_other_sessions(logged_in):
    first = logged_in.cookies.get("session_id")
    assert logged_in.post("/api/auth/login", json={"username": "alice", "password": "secret123456"}).status_code == 200
    second = logged_in.cookies.get("session_id")
    r = logged_in.patch("/api/auth/me", json={"username": "alice2", "current_password": "secret123456"})
    assert r.status_code == 200, r.text
    assert _session_tokens(logged_in) == {sha256(token.encode()).digest() for token in {first, second}}


def test_deleting_the_account_removes_its_sessions_and_profiles(bootstrap_admin, logged_in):
    import sqlite3
    r = logged_in.post("/api/profiles", json={"name": "P", "server_url": "https://demo.elabftw.net", "api_key": "k"})
    assert r.status_code == 200, r.text
    assert logged_in.post("/api/auth/login", json={"username": "alice", "password": "secret123456"}).status_code == 200
    with sqlite3.connect(logged_in.db_path) as db:
        uid = db.execute("SELECT id FROM users WHERE username='alice'").fetchone()[0]
        assert db.execute("SELECT count(*) FROM sessions WHERE user_id=?", (uid,)).fetchone()[0] == 2
        assert db.execute("SELECT count(*) FROM profiles WHERE user_id=?", (uid,)).fetchone()[0] == 1
    assert logged_in.request("DELETE", "/api/auth/me", json={"password": "secret123456"}).status_code == 200
    with sqlite3.connect(logged_in.db_path) as db:
        assert db.execute("SELECT count(*) FROM users WHERE id=?", (uid,)).fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM sessions WHERE user_id=?", (uid,)).fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM profiles WHERE user_id=?", (uid,)).fetchone()[0] == 0
        # Foreign keys are enforced on the app's connections: a row for a user
        # that does not exist is refused (checked on a fresh connection with the
        # same pragma the app sets).
        db.execute("PRAGMA foreign_keys=ON")
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("INSERT INTO sessions (user_id, token, expires_at, created_at) VALUES (?, 'orphan', '2099-01-01', '2026-01-01')", (uid,))


def test_app_connections_enforce_foreign_keys(tmp_path):
    """The DatabaseManager turns SQLite foreign keys on for every connection."""
    import asyncio
    from sqlalchemy import text
    from sqlalchemy.exc import IntegrityError
    from database import DatabaseManager
    from models import Session

    async def scenario():
        db = DatabaseManager(f"sqlite+aiosqlite:///{tmp_path / 'fk.db'}")
        await db.init_db()
        try:
            async with db.get_session() as s:
                assert (await s.execute(text("PRAGMA foreign_keys"))).scalar() == 1
                from datetime import datetime, timedelta
                s.add(Session(user_id=4242, token_hash=sha256(b"orphan").digest(), expires_at=datetime.utcnow() + timedelta(hours=1)))
                with pytest.raises(IntegrityError):
                    await s.commit()
                await s.rollback()   # leave the session usable for the context manager's exit
        finally:
            await db.close()

    asyncio.run(scenario())
