"""Choice persistence, account IDs, and the app's llm-mouths contract."""

import asyncio
from contextlib import closing
import json
import re
import sqlite3
from urllib.error import URLError
from unittest.mock import AsyncMock, Mock

from fastapi.testclient import TestClient
from llm_mouths import contract
import pytest

from conftest import OLLAMA_MOUTH, VISION_MODEL
import database
import llm_registry
import main
from test_llm import WORK, answer, ndjson

LOGIN = "/api/llm/login"
MODEL = "/api/llm/model"


def register_and_login(client, username):
    credentials = {"username": username, "password": "secret123456"}
    assert client.post("/api/auth/register", json=credentials).status_code == 200
    response = client.post("/api/auth/login", json=credentials)
    assert response.status_code == 200
    return response.json()["id"]


def public_id_for(client, username):
    with sqlite3.connect(client.db_path) as db:
        return db.execute("SELECT public_id FROM users WHERE username=?", (username,)).fetchone()[0]


def test_A15_upgrades_old_users_and_fills_empty_ids_on_restart(tmp_path, monkeypatch):
    path = tmp_path / "old.db"
    monkeypatch.setattr(database, "DATABASE_PATH", path)
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, username VARCHAR(255) NOT NULL, "
                   "password_hash VARCHAR(255) NOT NULL, created_at DATETIME)")
        db.execute("INSERT INTO users VALUES (1, 'old', 'unused', NULL)")

    async def start():
        manager = database.DatabaseManager(f"sqlite+aiosqlite:///{path}")
        try:
            await manager.init_db()
        finally:
            await manager.close()

    asyncio.run(start())
    with sqlite3.connect(path) as db:
        original, selected = db.execute("SELECT public_id, llm_choice FROM users").fetchone()
        assert re.fullmatch(r"[0-9a-f]{32}", original)
        assert selected is None
        assert llm_registry.valid_public_id(original)
        assert not llm_registry.valid_public_id("A" + original[1:])
        assert not llm_registry.valid_public_id(original + "\n")
        assert ("ix_users_public_id", 1) in {
            (row[1], row[2]) for row in db.execute("PRAGMA index_list(users)")
        }
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("INSERT INTO users (username, password_hash, public_id) VALUES ('duplicate', 'x', ?)",
                       (original,))
        db.execute("INSERT INTO users (username, password_hash) VALUES ('null-id', 'x')")
        db.execute("INSERT INTO users (username, password_hash, public_id) VALUES ('empty-id', 'x', '')")

    asyncio.run(start())
    with sqlite3.connect(path) as db:
        ids = [row[0] for row in db.execute("SELECT public_id FROM users ORDER BY id")]
        assert ids[0] == original
        assert len(set(ids)) == 3
        assert all(llm_registry.valid_public_id(value) for value in ids)


def test_A18_choice_rows_and_per_user_persistence(logged_in, configure_llm, monkeypatch):
    cloud = {"id": "cloud", "kind": "openai-api", "base_url": "https://api.example.test/v1", "model": "cloud"}
    registry = configure_llm([OLLAMA_MOUTH, cloud])
    original_choices = registry.choices

    def choices_with_extra_fields(*args, **kwargs):
        return [{**row, "future_field": "extra"}
                for row in original_choices(*args, **kwargs)]

    monkeypatch.setattr(registry, "choices", choices_with_extra_fields)
    expected = {
        "id": "ollama", "kind": "ollama", "label": "Ollama", "external": True,
        "images": True, "available": True, "reason": None, "notice": None, "model": VISION_MODEL,
        "default": True, "image_limits": None, "structured": True, "future_field": "extra",
    }
    response = logged_in.get("/api/llm/choices").json()
    assert response["state"] == {"code": None, "args": {}}
    assert response["selected"] is None
    assert expected.items() <= response["choices"][0].items()
    assert logged_in.put("/api/llm/choice", json={"id": "ollama"}).json() == {"selected": "ollama"}
    with closing(TestClient(main.app, base_url="https://testserver")) as other:
        register_and_login(other, "bob")
        assert other.get("/api/llm/choices").json()["selected"] is None
        assert other.put("/api/llm/choice", json={"id": "cloud"}).json() == {"selected": "cloud"}
        assert other.get("/api/llm/choices").json()["selected"] == "cloud"
    assert logged_in.get("/api/llm/choices").json()["selected"] == "ollama"


def test_A18_model_choices_are_saved_per_account_and_llm_until_reset_or_deletion(bootstrap_admin, logged_in, configure_llm):
    local = {**OLLAMA_MOUTH, "model_choices": [VISION_MODEL, "alternate"]}
    other_mouth = {**OLLAMA_MOUTH, "id": "other", "model_choices": [VISION_MODEL, "other-model"]}
    configure_llm([local, other_mouth])
    alice = public_id_for(logged_in, "alice")
    assert logged_in.get("/api/llm/choices").json()["models_selected"] == {}
    assert logged_in.put(MODEL, json={"mouth_id": "ollama", "model": "alternate"}).json() == {
        "mouth_id": "ollama", "model": "alternate",
    }
    assert logged_in.put("/api/llm/choice", json={"id": "other"}).status_code == 200
    assert logged_in.put(MODEL, json={"mouth_id": "other", "model": "other-model"}).status_code == 200
    assert logged_in.put("/api/llm/choice", json={"id": "ollama"}).status_code == 200
    assert logged_in.get("/api/llm/choices").json()["models_selected"] == {
        "ollama": "alternate", "other": "other-model",
    }
    with closing(TestClient(main.app, base_url="https://testserver")) as bob:
        register_and_login(bob, "bob")
        assert bob.get("/api/llm/choices").json()["models_selected"] == {}
        assert bob.put(MODEL, json={"mouth_id": "ollama", "model": VISION_MODEL}).status_code == 200
        assert logged_in.get("/api/llm/choices").json()["models_selected"]["ollama"] == "alternate"
        assert logged_in.put(MODEL, json={"mouth_id": "other", "model": None}).status_code == 200
        assert logged_in.get("/api/llm/choices").json()["models_selected"] == {"ollama": "alternate"}

        assert logged_in.request("DELETE", "/api/auth/me", json={"password": "secret123456"}).status_code == 200
        with sqlite3.connect(logged_in.db_path) as db:
            assert db.execute("SELECT 1 FROM llm_model_choices WHERE public_id=?", (alice,)).fetchall() == []
        register_and_login(logged_in, "alice")
        assert public_id_for(logged_in, "alice") != alice
        assert logged_in.get("/api/llm/choices").json()["models_selected"] == {}
        assert bob.get("/api/llm/choices").json()["models_selected"] == {"ollama": VISION_MODEL}


@pytest.mark.parametrize("model", ["private-unlisted-model", "", "  ", 42, ["alternate"], {"model": "alternate"}])
def test_model_save_rejects_invalid_values(logged_in, model):
    response = logged_in.put(MODEL, json={"mouth_id": "ollama", "model": model})
    assert response.status_code == 400
    assert response.json() == {"code": "model_not_allowed", "args": {}, "detail": "Selected model is unavailable"}
    assert logged_in.get("/api/llm/choices").json()["models_selected"] == {}


def test_model_save_rejects_unknown_or_unavailable_mouth(logged_in, configure_llm):
    configure_llm([{key: value for key, value in OLLAMA_MOUTH.items() if key != "model"}])
    for mouth, status, code in (("missing", 400, "mouth_not_found"), ("ollama", 409, "no_model")):
        response = logged_in.put(MODEL, json={"mouth_id": mouth, "model": None})
        assert response.status_code == status and response.json()["code"] == code


@pytest.mark.parametrize("remaining", [[], ["new-default"], ["new-default", "another-model"]])
def test_ask_and_extract_use_only_current_mouth_model_and_refuse_removed_model(logged_in, configure_llm, remaining):
    calls = []

    def opener(request, *, timeout):
        if request.full_url.endswith("/api/tags"):
            return ndjson({"models": [{"name": VISION_MODEL}]})
        assert request.full_url.endswith("/api/chat")
        calls.append(json.loads(request.data)["model"])
        return answer('{"title":"answer"}')

    local = {**OLLAMA_MOUTH, "model_choices": [VISION_MODEL, "alternate"],
             "models": {"vision": "alternate"}}
    other = {**OLLAMA_MOUTH, "id": "other", "model": "other-default"}
    openers = {"ollama": opener, "other": opener}
    configure_llm([local, other], openers=openers)
    choices = logged_in.get("/api/llm/choices?notices=1").json()["choices"]
    assert choices[0]["available"]
    assert choices[0]["notice"]["code"] == "model_not_listed"
    assert choices[0]["models"] == [VISION_MODEL, "alternate"]
    assert choices[0]["default_model"] == VISION_MODEL

    def check_model(expected):
        calls.clear()
        for endpoint, payload in WORK:
            response = logged_in.post(endpoint, json=payload)
            assert response.status_code == 200, response.json()
        assert calls == [expected] * len(WORK)

    # Leaving LLMRequest.model unset lets the component pick its vision default.
    check_model("alternate")
    assert logged_in.put(MODEL, json={"mouth_id": "ollama", "model": VISION_MODEL}).status_code == 200
    check_model(VISION_MODEL)
    assert logged_in.put("/api/llm/choice", json={"id": "other"}).status_code == 200
    check_model("other-default")
    assert logged_in.put("/api/llm/choice", json={"id": "ollama"}).status_code == 200
    check_model(VISION_MODEL)

    replacement = {**OLLAMA_MOUTH, "model": "new-default", "model_choices": remaining}
    if not remaining:
        del replacement["model"], replacement["model_choices"]
    configure_llm([replacement, other], openers=openers)
    assert logged_in.get("/api/llm/choices").json()["models_selected"] == {"ollama": VISION_MODEL}
    calls.clear()
    for endpoint, payload in WORK:
        response = logged_in.post(endpoint, json=payload)
        assert response.status_code == 400 and response.json()["code"] == "model_not_allowed"
        assert response.json()["args"] == ({"reset_model": True} if len(remaining) <= 1 else {})
        assert VISION_MODEL not in response.text
    assert calls == []
    if not remaining:
        return
    assert logged_in.put(MODEL, json={"mouth_id": "ollama", "model": None}).status_code == 200
    check_model("new-default")


@pytest.mark.parametrize("saved", [False, True])
def test_unknown_and_unconfigured_choices(logged_in, configure_llm, saved):
    if saved:
        assert logged_in.put("/api/llm/choice", json={"id": "ollama"}).status_code == 200
    configure_llm([{key: value for key, value in OLLAMA_MOUTH.items() if key != "model"}])
    row, = logged_in.get("/api/llm/choices").json()["choices"]
    assert row["model"] is None and not row["available"]
    assert row["reason"] == {"code": "no_model", "args": {}}
    for mouth, status, code in (("unknown", 400, "mouth_not_found"), ("ollama", 409, "no_model")):
        response = logged_in.put("/api/llm/choice", json={"id": mouth})
        assert response.status_code == status and response.json()["code"] == code
    assert logged_in.get("/api/llm/choices").json()["selected"] == ("ollama" if saved else None)
    for endpoint, payload in WORK:
        response = logged_in.post(endpoint, json=payload)
        assert response.status_code == 409 and response.json()["code"] == "no_model"


@pytest.mark.parametrize("removed,status,code", [
    (True, 400, "mouth_not_found"), (False, 409, "unreachable"),
])
def test_saved_choice_is_rechecked_without_fallback(logged_in, configure_llm, removed, status, code):
    alternative = {**OLLAMA_MOUTH, "id": "fallback"}
    assert logged_in.put("/api/llm/choice", json={"id": "ollama"}).status_code == 200
    calls = []

    def unavailable(request, *, timeout):
        calls.append(request.full_url)
        assert request.full_url.endswith("/api/chat")
        raise URLError("offline")

    def unexpected(request, *, timeout):
        pytest.fail("A saved choice must never fall back")

    configure_llm([alternative] if removed else [OLLAMA_MOUTH, alternative], default="fallback",
                  openers={"ollama": unavailable, "fallback": unexpected})
    for endpoint, payload in WORK:
        response = logged_in.post(endpoint, json={**payload, "llm_id": "fallback"})
        assert response.status_code == status and response.json()["code"] == code
    assert len(calls) == (0 if removed else len(WORK))


@pytest.mark.parametrize("saved", [False, True])
def test_unlisted_model_reaches_ollama_without_a_probe(logged_in, configure_llm, saved):
    calls = []

    def opener(request, *, timeout):
        calls.append(request.full_url)
        if request.full_url.endswith("/api/tags"):
            return ndjson({"models": [{"name": "other-model"}]})
        assert request.full_url.endswith("/api/chat")
        return answer('{"title":"answer"}')

    configure_llm(openers={"ollama": opener})
    if saved:
        assert logged_in.put("/api/llm/choice", json={"id": "ollama"}).status_code == 200
    calls.clear()
    for endpoint, payload in WORK:
        response = logged_in.post(endpoint, json=payload)
        assert response.status_code == 200 and response.json()["model"] == VISION_MODEL
    assert len(calls) == len(WORK) and all(url.endswith("/api/chat") for url in calls)


@pytest.mark.parametrize("saved", [False, True])
def test_ai_off_with_or_without_previous_choice(logged_in, configure_llm, saved):
    if saved:
        assert logged_in.put("/api/llm/choice", json={"id": "ollama"}).status_code == 200
    configure_llm([], default=None)
    assert logged_in.get("/api/llm/choices").json() == {
        "state": {"code": "ai_off", "args": {}}, "choices": [],
        "selected": "ollama" if saved else None,
        "models_selected": {},
    }
    assert logged_in.get("/api/llm/status").json() == {"enabled": False, "reason": "ai_off"}
    for endpoint, payload in WORK:
        response = logged_in.post(endpoint, json=payload)
        assert response.status_code == 503 and response.json()["code"] == "ai_off"


def test_missing_default_does_not_select_a_mouth_automatically(logged_in, configure_llm):
    configure_llm(default=None)
    for endpoint, payload in WORK:
        response = logged_in.post(endpoint, json=payload)
        assert response.status_code == 409 and response.json()["code"] == "backend_unavailable"


def test_A16_picker_and_login_routes_require_authentication(client):
    assert client.get("/api/llm/choices").status_code == 401
    assert client.put("/api/llm/choice", json={"id": "claude"}).status_code == 401
    assert client.put(MODEL, json={"mouth_id": "claude", "model": None}).status_code == 401
    assert client.get(LOGIN + "/state", params={"mouth_id": "claude"}).status_code == 401
    assert client.get(LOGIN + "/result", params={"handle": "test"}).status_code == 401
    for route, body in (
        ("/start", {"mouth_id": "claude"}), ("/finish", {"handle": "test", "code": "test"}),
        ("/cancel", {"handle": "test"}),
    ):
        assert client.post(LOGIN + route, json=body).status_code == 401


def test_login_routes_and_shutdown_use_registry_boundary(logged_in, monkeypatch):
    user = public_id_for(logged_in, "alice")
    waiting = {"state": "waiting"}
    success = {
        "state": "logged_in", "mouth_id": "claude", "login": {"exists": True, "status": "logged_in"},
    }
    failure = {"state": "failed", "code": "login_expired", "args": {"reason": "expired"}}
    begin = Mock(return_value=waiting)
    progress = AsyncMock(side_effect=[waiting, success, failure, {"state": "cancelled"}])
    cancel_all = AsyncMock()
    monkeypatch.setattr(llm_registry, "login_begin_finish", begin)
    monkeypatch.setattr(llm_registry, "login_progress", progress)
    monkeypatch.setattr(llm_registry, "cancel_all_logins", cancel_all)
    monkeypatch.setattr(main, "elabftw_client", None)

    handle = "handle-from-replacement"
    submitted = logged_in.post(LOGIN + "/finish", json={"handle": handle, "code": "code"})
    assert submitted.status_code == 202 and submitted.json() == waiting
    begin.assert_called_once_with(
        user, handle, "code", record_login=main.auth.db_manager.record_llm_login_from_worker,
    )
    for expected in (waiting, success, failure, {"state": "cancelled"}):
        result = logged_in.get(LOGIN + "/result", params={"handle": handle})
        assert result.status_code == 200 and result.json() == expected
        assert result.headers["Cache-Control"] == "no-store"
        progress.assert_awaited_with(
            user, handle, record_login=main.auth.db_manager.record_llm_login_from_worker,
        )

    asyncio.run(main.shutdown_event())
    cancel_all.assert_awaited_once_with()


def test_component_contract_through_benchlens(tmp_path):
    contract.check_all(llm_registry.configure, tmp_path)
