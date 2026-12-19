"""
Shared test fixtures.

Environment variables are set BEFORE `main` is imported so that Settings
resolves to test values regardless of any local .env file (real environment
variables take precedence over the dotenv source in pydantic-settings).
Outbound HTTP uses respx or an injected llm-mouths opener.
"""

from io import BytesIO
import asyncio
import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

TEST_SECRET = "test-jwt-secret-0123456789abcdef"

os.environ["JWT_SECRET"] = TEST_SECRET
os.environ["ELABFTW_URL"] = "http://elabftw.test"
os.environ["PRESET_ELABFTW_URLS"] = ""
for name in list(os.environ):
    if name.startswith("LLM_"):
        del os.environ[name]
_llm_homes = TemporaryDirectory()
os.environ["LLM_KIND"] = "ollama"
os.environ["LLM_LOGIN_ROOT"] = _llm_homes.name
os.environ["LLM_URL"] = "http://ollama.test:11434"
os.environ["LLM_MODEL"] = "test-vision-model"
os.environ["LLM_IMAGES"] = "true"
os.environ["TLS_VERIFY"] = "true"
os.environ["SESSION_COOKIE_SECURE"] = "true"
os.environ["PROXY_ALLOWED_HOSTS"] = ""
os.environ["ALLOWED_HOSTS"] = "testserver"

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest
from fastapi.testclient import TestClient

import auth_router
import main
import llm_registry
import profiles_router
import proxy_policy
from database import (
    CryptoUtils,
    DatabaseManager,
    get_encryption_key,
    get_legacy_encryption_key,
    load_or_create_salt,
)

# Answers of the fake resolver below. Hosts the tests connect to get a public
# address (nothing is ever sent to it: respx mocks every upstream), and the
# names that the outbound target policy must refuse get private ones. A name
# mapped to None does not resolve at all. Any other name gets DEFAULT_FAKE_ADDRESS.
FAKE_DNS = {
    "demo.elabftw.net": ["93.184.216.10"],
    "unreachable.example.org": ["93.184.216.20"],
    "elab.example.org": ["93.184.216.30"],
    "anywhere.example.org": ["93.184.216.50"],
    "evil.example.com": ["93.184.216.60"],
    "localhost": ["127.0.0.1"],
    "internal.lab.lan": ["10.0.0.5"],
    "dual.example.org": ["93.184.216.80", "192.168.1.9"],   # one public, one private answer
    "nxdomain.example.org": None,
}
DEFAULT_FAKE_ADDRESS = "93.184.216.99"


OLLAMA = os.environ["LLM_URL"]
VISION_MODEL = os.environ["LLM_MODEL"]
OLLAMA_MOUTH = {
    "id": "ollama", "kind": "ollama", "label": "Ollama",
    "base_url": OLLAMA, "model": VISION_MODEL, "images": True,
}


@pytest.fixture(autouse=True)
def configure_llm(tmp_path, monkeypatch):
    """Replace the app registry per test and refuse unmocked LLM HTTP."""
    monkeypatch.setattr(llm_registry, "_registry", llm_registry._registry)
    llm_registry.open_logins()

    def configure(mouths=None, *, default="ollama", openers=None, **kwargs):
        mouths = [OLLAMA_MOUTH] if mouths is None else mouths
        config = {"version": 1, "login_root": str(tmp_path / "llm-homes"), "mouths": mouths}
        if default is not None:
            config["default"] = default
        if openers is None:
            def opener(request, *, timeout):
                if request.full_url == OLLAMA + "/api/tags":
                    return BytesIO(b'{"models": []}')
                pytest.fail(f"Unexpected LLM HTTP request to {request.full_url}")
            openers = {mouth["id"]: opener for mouth in mouths}
        return llm_registry.configure(config, openers=openers, **kwargs)

    configure()
    return configure


@pytest.fixture(autouse=True)
def fake_dns(monkeypatch):
    """
    No real name resolution in tests: proxy_policy resolves names from FAKE_DNS.

    Returns the (mutable) table so a test can change an answer, e.g. to make a
    name point at a private address after a profile was created. Outbound-proxy
    environment variables are cleared so the pinned-connection path is always
    the one under test, whatever the developer's shell exports.
    """
    table = dict(FAKE_DNS)

    async def resolve(host, port):
        answers = table.get(host, [DEFAULT_FAKE_ADDRESS])
        if answers is None:
            raise proxy_policy.TargetRefused(f"the host {host!r} could not be resolved")
        return list(answers)

    monkeypatch.setattr(proxy_policy, "resolve_addresses", resolve)
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY"):
        monkeypatch.delenv(name, raising=False)
        monkeypatch.delenv(name.lower(), raising=False)
    return table


@pytest.fixture()
def client(tmp_path):
    """
    TestClient wired to a fresh temporary database.

    The base URL is https so that the Secure session cookie is stored and
    echoed back by the test client's cookie jar.
    """
    db_path = tmp_path / "test.db"
    db = DatabaseManager(f"sqlite+aiosqlite:///{db_path}")
    salt = load_or_create_salt(tmp_path / "salt.bin")
    crypto = CryptoUtils(
        get_encryption_key(TEST_SECRET, salt),
        legacy_key=get_legacy_encryption_key(TEST_SECRET),
    )
    asyncio.run(db.init_db())
    auth_router.init_auth(
        db, crypto, secure_cookie=main.settings.session_cookie_secure,
        registration=auth_router.RegistrationSettings(admin_validate=False),
    )
    profiles_router.init_profiles(db, crypto)

    test_client = TestClient(main.app, base_url="https://testserver")
    test_client.db_path = db_path  # for raw-file inspection in tests
    yield test_client
    test_client.close()
    asyncio.run(db.close())


@pytest.fixture()
def bootstrap_admin(client):
    """Leave an administrator in place for tests that delete their own account."""
    response = client.post("/api/auth/register", json={"username": "owner", "password": "secret123456"})
    assert response.status_code == 200, response.text


@pytest.fixture()
def logged_in(client):
    """Client with a registered and logged-in user."""
    r = client.post(
        "/api/auth/register",
        json={"username": "alice", "password": "secret123456"},
    )
    assert r.status_code == 200, r.text
    r = client.post(
        "/api/auth/login",
        json={"username": "alice", "password": "secret123456"},
    )
    assert r.status_code == 200, r.text
    return client
