"""Authentication flow: register, login, session cookie, me, logout."""


def test_register_success(client):
    r = client.post("/api/auth/register", json={"username": "bob", "password": "secret123456"})
    assert r.status_code == 200
    assert "successful" in r.json()["message"].lower()


def test_A09_register_duplicate_username(client):
    payload = {"username": "bob", "password": "secret123456"}
    assert client.post("/api/auth/register", json=payload).status_code == 200
    r = client.post("/api/auth/register", json=payload)
    assert r.status_code == 400
    assert r.json()["detail"]["code"] == "duplicate_user"


def test_A29_register_rejects_short_credentials(client):
    r = client.post("/api/auth/register", json={"username": "ab", "password": "secret123456"})
    assert r.status_code == 422
    r = client.post("/api/auth/register", json={"username": "carol", "password": "12345"})
    assert r.status_code == 400
    assert r.json()["detail"]["en"] == "Use at least 12 characters."


def test_login_wrong_password(client):
    client.post("/api/auth/register", json={"username": "bob", "password": "secret123456"})
    r = client.post("/api/auth/login", json={"username": "bob", "password": "wrong-password"})
    assert r.status_code == 401


def test_login_unknown_user(client):
    r = client.post("/api/auth/login", json={"username": "nobody", "password": "whatever"})
    assert r.status_code == 401


def test_login_sets_hardened_session_cookie(client):
    client.post("/api/auth/register", json={"username": "bob", "password": "secret123456"})
    r = client.post("/api/auth/login", json={"username": "bob", "password": "secret123456"})
    assert r.status_code == 200
    cookie = r.headers.get("set-cookie", "")
    assert "session_id=" in cookie
    assert "httponly" in cookie.lower()
    assert "secure" in cookie.lower()
    assert "samesite=strict" in cookie.lower()


def test_me_requires_authentication(client):
    r = client.get("/api/auth/me")
    assert r.status_code == 401


def test_me_returns_current_user(logged_in):
    r = logged_in.get("/api/auth/me")
    assert r.status_code == 200
    assert r.json()["username"] == "alice"


def test_logout_invalidates_session(logged_in):
    assert logged_in.get("/api/auth/me").status_code == 200
    r = logged_in.post("/api/auth/logout")
    assert r.status_code == 200
    assert logged_in.get("/api/auth/me").status_code == 401


def test_session_cookie_is_random_per_login(client):
    client.post("/api/auth/register", json={"username": "bob", "password": "secret123456"})
    tokens = set()
    for _ in range(2):
        r = client.post("/api/auth/login", json={"username": "bob", "password": "secret123456"})
        cookie = r.headers["set-cookie"]
        token = cookie.split("session_id=")[1].split(";")[0]
        tokens.add(token)
    assert len(tokens) == 2
    assert all(len(t) == 64 for t in tokens)  # secrets.token_hex(32)


def test_session_expiry_follows_setting(client):
    """Cookie max-age and DB expiry are driven by SESSION_EXPIRY_HOURS."""
    import auth_router
    assert auth_router.SESSION_EXPIRY_HOURS == 24  # test default
    client.post("/api/auth/register", json={"username": "bob", "password": "secret123456"})
    r = client.post("/api/auth/login", json={"username": "bob", "password": "secret123456"})
    assert "max-age=86400" in r.headers["set-cookie"].lower()


def test_expired_session_is_rejected(logged_in, monkeypatch):
    """A session past its expiry must not authenticate, even if the cookie is sent."""
    from datetime import datetime, timedelta
    import models
    real_utcnow = datetime.utcnow

    class FutureDatetime(datetime):
        @classmethod
        def utcnow(cls):
            return real_utcnow() + timedelta(hours=25)

    monkeypatch.setattr(models, "datetime", FutureDatetime)
    assert logged_in.get("/api/auth/me").status_code == 401
