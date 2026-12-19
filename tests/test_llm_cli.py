"""Exercise login and CLI requests using disposable command-line programs."""

import asyncio
import base64
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, aclosing, closing, suppress
import errno
import json
import os
import shutil
import signal
import socket
import sqlite3
from pathlib import Path
import subprocess
import sys
import time
from threading import BoundedSemaphore, Event
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from fastapi.testclient import TestClient
import httpx
from llm_mouths import Chunk, ConfigError, login
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from conftest import OLLAMA_MOUTH
import llm_registry
import main
from test_llm import IMAGE, PNG, WORK, answer, ndjson
from test_llm_registry import LOGIN, MODEL, public_id_for, register_and_login

URL = "https://login.example.test/auth"
DEVICE_CODE = "AB12-CD345"
USER_CODE = "private-user-code"
ANSWER = '{"title":"fake result"}'
CODEX_AUTH_ARGS = ("-c", 'cli_auth_credentials_store="file"')


@pytest.fixture(params=["claude", "chatgpt"])
def kind(request):
    return request.param


@pytest.fixture
def cli(tmp_path, configure_llm, logged_in, monkeypatch):
    users = [public_id_for(logged_in, "alice")]
    os_home = tmp_path / "os-home"
    os_home.mkdir()
    monkeypatch.setattr(login, "_os_home", lambda: str(os_home))

    def make(kind, *, mode="ok", extra=None, structured=False, model_choices=None):
        script = tmp_path / ("claude" if kind == "claude" else "codex")
        capture = tmp_path / "capture.json"
        sign_in = tmp_path / "sign-in"
        pid = tmp_path / f"{kind}.pid"
        config = (kind, mode, extra, str(capture), str(sign_in), str(pid),
                  URL, DEVICE_CODE, USER_CODE, ANSWER, CODEX_AUTH_ARGS)
        script.write_text(f"#!{sys.executable}\nCONFIG = {config!r}\n" + '''import json, os, sys, time
from pathlib import Path
kind, mode, extra, capture, sign_in, pid, url, device, code, answer, codex_auth = CONFIG
args = sys.argv[1:]
home = Path(os.environ["CLAUDE_CONFIG_DIR" if kind == "claude" else "CODEX_HOME"])
logged_in = home / "logged-in"
if args in (["auth", "status"], ["login", "status", *codex_auth]):
    if mode == "silent_status":
        time.sleep(60)
    if mode == "slow_status_once" and logged_in.exists():
        check = home / "first-status"
        if not check.exists():
            check.write_text(str(os.getpid()))
            time.sleep(60)
    sys.exit(0 if logged_in.exists() else 1)
if args in (["auth", "logout"], ["logout", *codex_auth]):
    Path(capture).with_suffix(".logout").write_text(json.dumps({
        "args": args, "home": str(home), "logged_in": logged_in.is_file(),
    }))
    if mode == "logout_failed":
        print("private logout diagnostic", file=sys.stderr)
        sys.exit(1)
    logged_in.unlink()
    sys.exit(0)
if args in (["auth", "login"], ["login", "--device-auth", *codex_auth]):
    Path(pid).write_text(str(os.getpid()))
    print(url, flush=True)
    if kind == "claude":
        if sys.stdin.readline().rstrip("\\n") != code:
            print("private diagnostic: " + code, flush=True)
            sys.exit(1)
    else:
        print(device, flush=True)
        while not Path(sign_in).exists():
            time.sleep(.01)
    if mode == "linger":
        Path(pid).with_suffix(".code-received").touch()
        time.sleep(60)
    logged_in.touch()
    if mode == "saved_then_linger":
        time.sleep(60)
    if mode == "saved_then_nonzero":
        sys.exit(1)
    sys.exit(0)

files = [Path(args[i + 1]) for i, arg in enumerate(args) if arg == "-i"]
record = {"args": args, "stdin": sys.stdin.read(), "cwd": os.getcwd(), "env": dict(os.environ),
          "files": [(str(path), path.read_bytes().hex(), path.stat().st_mode & 0o777) for path in files]}
Path(capture).write_text(json.dumps(record))
def emit(event):
    print(json.dumps(event), flush=True)
if mode == "timeout":
    time.sleep(60)
if kind == "claude":
    init = {"type": "system", "subtype": "init", "cwd": os.getcwd(), "model": "reported-model",
            "tools": [], "mcp_servers": [], "skills": [], "slash_commands": []}
    if mode == "unsafe_init":
        init.update(extra)
    if mode != "missing_init":
        emit(init)
    if mode == "tool":
        emit({"type": "assistant", "message": {"content": [{"type": "tool_use"}]}})
    emit({"type": "result", "result": extra if mode == "provider_error" else answer,
          "is_error": mode == "provider_error"})
else:
    if mode != "missing_init":
        emit({"type": "thread.started", "thread_id": "fake-thread"})
    if mode == "tool":
        emit({"type": "item.started", "item": {"type": extra or "command_execution"}})
    emit({"type": "item.completed", "item": {"type": "todo_list", "items": []}})
    emit({"type": "item.completed", "item": {"type": "agent_message", "text": answer}})
    emit({"type": "turn.completed", "usage": {"input_tokens": extra if mode == "usage" else 0}})
''')
        script.chmod(0o700)
        calls = []

        def runner(args, *, env, cwd, timeout):
            logout_args = ["auth", "logout"] if kind == "claude" else ["logout", *CODEX_AUTH_ARGS]
            if args[1:] == logout_args:
                if mode == "logout_timeout":
                    raise subprocess.TimeoutExpired(args, timeout)
                if mode == "logout_exception":
                    raise RuntimeError("private logout diagnostic")
                return subprocess.run(
                    args, env=env, cwd=cwd, timeout=timeout, stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                )
            status_args = ["auth", "status"] if kind == "claude" else ["login", "status", *CODEX_AUTH_ARGS]
            assert args[1:] == status_args
            home = Path(env["CLAUDE_CONFIG_DIR" if kind == "claude" else "CODEX_HOME"])
            calls.append(str(home))
            return subprocess.CompletedProcess(args, 0 if (home / "logged-in").exists() else 1)

        mouth = {"id": kind, "kind": kind, "label": "Test CLI", "executable": str(script),
                 "model": "configured-model", "structured": structured}
        if model_choices is not None:
            mouth["model_choices"] = model_choices
        if kind == "chatgpt":
            mouth["confirmed"] = True
        registry = configure_llm([OLLAMA_MOUTH, mouth], default=kind, login_runner=runner)
        return Path(registry.login_root), capture, sign_in, pid, calls

    yield make, users
    for user in users:
        llm_registry.purge_user(user)


@pytest.fixture
def two_cli_mouths(cli, configure_llm):
    make, users = cli
    root, *_ = make("claude")
    claude = llm_registry._registry.config["mouths"][-1]
    make("chatgpt")
    chatgpt = llm_registry._registry.config["mouths"][-1]
    configure_llm([OLLAMA_MOUTH, claude, chatgpt])
    return root, users


def start(client, kind):
    return client.post(LOGIN + "/start", json={"mouth_id": kind})


def state(client, kind):
    return client.get(LOGIN + "/state", params={"mouth_id": kind})


def result(client, token):
    return client.get(LOGIN + "/result", params={"handle": token})


def wait_for_result(client, token):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        response = result(client, token)
        assert response.status_code == 200
        if response.json()["state"] != "waiting":
            return response
        time.sleep(0.02)
    pytest.fail("Login result did not become terminal")


def mark_logged_in(root, user, kind):
    home = root / user / kind
    home.mkdir(parents=True)
    (home / "logged-in").touch()
    return home


@pytest.mark.parametrize("selected", [None, "ollama", "claude"])
def test_ask_and_extract_check_only_selected_mouth_login(logged_in, cli, configure_llm, selected):
    make, users = cli
    root, *_ = make("claude")
    claude = llm_registry._registry.config["mouths"][-1]
    make("chatgpt")
    chatgpt = llm_registry._registry.config["mouths"][-1]
    mark_logged_in(root, users[0], "claude")
    mark_logged_in(root, users[0], "chatgpt")
    calls = []

    def runner(args, *, env, cwd, timeout):
        if args[1:3] in (["auth", "status"], ["login", "status"]):
            calls.append(Path(args[0]).name)
        return subprocess.CompletedProcess(args, 0)

    def opener(request, *, timeout):
        if request.full_url.endswith("/api/tags"):
            return ndjson({"models": [{"name": OLLAMA_MOUTH["model"]}]})
        assert request.full_url.endswith("/api/chat")
        return answer(ANSWER)

    configure_llm([OLLAMA_MOUTH, claude, chatgpt], login_runner=runner, openers={"ollama": opener})
    response = logged_in.get("/api/llm/choices")
    assert response.status_code == 200
    assert calls == ["claude", "codex"]
    if selected is not None:
        calls.clear()
        assert logged_in.put("/api/llm/choice", json={"id": selected}).status_code == 200
        assert calls == ["claude", "codex"]

    for endpoint, payload in WORK:
        calls.clear()
        response = logged_in.post(endpoint, json=payload)
        assert response.status_code == 200, response.json()
        assert response.json()["mouth_id"] == (selected or "ollama")
        # The selected CLI checks once for choices and once before streaming.
        assert calls == (["claude", "claude"] if selected == "claude" else [])


def wait_for_file(path):
    deadline = time.monotonic() + 5
    while not path.exists() and time.monotonic() < deadline:
        time.sleep(0.01)
    assert path.exists()


def assert_dead(pid):
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


def test_login_ownership_double_start_state_and_cancel(logged_in, cli, kind, caplog):
    make, users = cli
    root, _, sign_in, pid, calls = make(kind)
    assert state(logged_in, kind).json() == {
        "mouth_id": kind, "exists": False, "status": "missing", "ever_logged_in": False,
    }
    for endpoint, payload in WORK:
        response = logged_in.post(endpoint, json=payload)
        assert response.status_code == 409 and response.json()["code"] == "no_login_for_user"
    response = logged_in.put("/api/llm/choice", json={"id": kind})
    assert response.status_code == 409 and response.json()["code"] == "no_login_for_user"

    started = start(logged_in, kind)
    assert started.status_code == 200 and started.headers["Cache-Control"] == "no-store"
    token = started.json()["handle"]
    expected_code = DEVICE_CODE if kind == "chatgpt" else None
    assert started.json() == {"handle": token, "url": URL, "code": expected_code}
    assert result(logged_in, token).json() == {"state": "waiting"}
    duplicate = start(logged_in, kind)
    assert duplicate.status_code == 409 and duplicate.json()["code"] == "login_in_progress"
    assert DEVICE_CODE not in duplicate.text
    recovered = state(logged_in, kind)
    assert recovered.headers["Cache-Control"] == "no-store"
    login_state = recovered.json()
    pending = login_state.pop("pending")
    timeout = login.CLAUDE_LOGIN_TIMEOUT if kind == "claude" else login.CHATGPT_LOGIN_TIMEOUT
    assert 0 < pending.pop("expires_in_ms") <= timeout * 1000
    expected = {"handle": token, "phase": "started", "kind": kind, "url": URL}
    if kind == "chatgpt":
        expected["code"] = DEVICE_CODE
    assert pending == expected
    assert login_state == {
        "mouth_id": kind, "exists": True, "status": "logged_out", "ever_logged_in": False,
    }

    with closing(TestClient(main.app, base_url="https://testserver")) as other:
        register_and_login(other, "bob")
        users.append(public_id_for(logged_in, "bob"))
        assert state(other, kind).json() == {
            "mouth_id": kind, "exists": False, "status": "missing", "ever_logged_in": False,
        }
        for route in ("finish", "cancel"):
            rejected = other.post(LOGIN + "/" + route, json={"handle": token, "code": USER_CODE})
            assert rejected.status_code == 404 and rejected.json()["code"] == "login_handle_closed"
            assert USER_CODE not in rejected.text and DEVICE_CODE not in rejected.text

    malformed = logged_in.post(LOGIN + "/finish", json={"handle": token, "code": [USER_CODE]})
    assert malformed.status_code == 400 and USER_CODE not in malformed.text
    assert DEVICE_CODE not in repr(llm_registry._login_tokens[token])
    payload = {"handle": pending["handle"]}
    if kind == "claude":
        payload["code"] = USER_CODE
    finished = logged_in.post(LOGIN + "/finish", json=payload)
    assert finished.status_code == 202 and finished.json() == {"state": "waiting"}
    if kind == "chatgpt":
        assert result(logged_in, token).json() == {"state": "waiting"}
        sign_in.touch()
    finished = wait_for_result(logged_in, token)
    assert finished.headers["Cache-Control"] == "no-store"
    assert finished.json() == {
        "state": "logged_in", "mouth_id": kind, "login": {"exists": True, "status": "logged_in"},
    }
    with closing(sqlite3.connect(logged_in.db_path)) as db:
        assert db.execute("SELECT public_id, mouth_id FROM llm_login_history").fetchall() == [(users[0], kind)]
    assert state(logged_in, kind).json() == {
        "mouth_id": kind, "exists": True, "status": "logged_in", "ever_logged_in": True,
    }
    assert USER_CODE not in finished.text and DEVICE_CODE not in finished.text
    assert logged_in.post(LOGIN + "/finish", json=payload).status_code == 404
    assert token not in llm_registry._login_tokens
    assert (root / users[0] / kind / "logged-in").is_file()

    token = start(logged_in, kind).json()["handle"]
    if kind == "claude":
        (root / users[0] / kind / "logged-in").unlink()
        failure = logged_in.post(LOGIN + "/finish", json={"handle": token, "code": "wrong-secret"})
        assert failure.status_code == 202
        failure = wait_for_result(logged_in, token)
        assert failure.json() == {"state": "failed", "code": "login_failed", "args": {}}
        assert USER_CODE not in failure.text and "wrong-secret" not in failure.text
        token = start(logged_in, kind).json()["handle"]
    process = int(pid.read_text())
    canceled = logged_in.post(LOGIN + "/cancel", json={"handle": token})
    assert canceled.json() == {"code": None, "args": {}}
    assert result(logged_in, token).json() == {"state": "cancelled"}
    assert logged_in.post(LOGIN + "/cancel", json={"handle": token}).status_code == 404
    assert_dead(process)
    for secret in (USER_CODE, DEVICE_CODE, "wrong-secret"):
        assert secret not in caplog.text


def test_first_cancel_is_not_a_previous_login(logged_in, cli, kind):
    make, _ = cli
    make(kind)
    token = start(logged_in, kind).json()["handle"]
    assert logged_in.post(LOGIN + "/cancel", json={"handle": token}).status_code == 200
    assert state(logged_in, kind).json() == {
        "mouth_id": kind, "exists": True, "status": "logged_out", "ever_logged_in": False,
    }


def test_observed_login_history_is_account_scoped(bootstrap_admin, logged_in, cli, kind):
    make, users = cli
    root, *_ = make(kind)
    alice_home = mark_logged_in(root, users[0], kind)
    assert state(logged_in, kind).json()["ever_logged_in"] is True
    (alice_home / "logged-in").unlink()
    assert state(logged_in, kind).json() == {
        "mouth_id": kind, "exists": True, "status": "logged_out", "ever_logged_in": True,
    }

    with closing(TestClient(main.app, base_url="https://testserver")) as other:
        register_and_login(other, "bob")
        bob = public_id_for(logged_in, "bob")
        users.append(bob)
        bob_home = mark_logged_in(root, bob, kind)
        (bob_home / "logged-in").unlink()
        assert state(other, kind).json() == {
            "mouth_id": kind, "exists": True, "status": "logged_out", "ever_logged_in": False,
        }
        (bob_home / "logged-in").touch()
        assert state(other, kind).json()["ever_logged_in"] is True
        password = {"password": "secret123456"}
        assert logged_in.request("DELETE", "/api/auth/me", json=password).status_code == 200
        with closing(sqlite3.connect(logged_in.db_path)) as db:
            assert db.execute("SELECT public_id, mouth_id FROM llm_login_history").fetchall() == [(bob, kind)]
        assert other.request("DELETE", "/api/auth/me", json=password).status_code == 200

    register_and_login(logged_in, "alice")
    replacement = public_id_for(logged_in, "alice")
    assert replacement != users[0]
    users.append(replacement)
    new_home = mark_logged_in(root, replacement, kind)
    (new_home / "logged-in").unlink()
    assert state(logged_in, kind).json() == {
        "mouth_id": kind, "exists": True, "status": "logged_out", "ever_logged_in": False,
    }


def test_finish_after_timeout_is_closed_and_poll_keeps_reason(logged_in, cli, kind, monkeypatch):
    make, _ = cli
    timeout = "CLAUDE_LOGIN_TIMEOUT" if kind == "claude" else "CHATGPT_LOGIN_TIMEOUT"
    monkeypatch.setattr(login, timeout, 1)
    _, _, _, pid, _ = make(kind)
    token = start(logged_in, kind).json()["handle"]
    process = int(pid.read_text())

    deadline = llm_registry._login_tokens[token].deadline
    time.sleep(max(0, deadline - time.monotonic()) + 0.05)
    finished = logged_in.post(LOGIN + "/finish", json={"handle": token, "code": USER_CODE})
    assert finished.status_code == 404 and finished.json()["code"] == "login_handle_closed"
    failed = {"state": "failed", "code": "login_timeout", "args": {}}
    assert wait_for_result(logged_in, token).json() == failed
    assert result(logged_in, token).json() == failed
    assert logged_in.post(LOGIN + "/cancel", json={"handle": token}).status_code == 404
    assert_dead(process)


def test_shutdown_cancels_pending_and_finishing_logins(logged_in, cli, monkeypatch):
    make, users = cli
    _, _, _, pid, _ = make("claude", mode="linger")
    finishing_token = start(logged_in, "claude").json()["handle"]
    finishing_pid = int(pid.read_text())
    with closing(TestClient(main.app, base_url="https://testserver")) as other:
        register_and_login(other, "bob")
        users.append(public_id_for(logged_in, "bob"))
        pending_token = start(other, "claude").json()["handle"]
        pending_pid = int(pid.read_text())
    cancel_all = Mock(wraps=login.cancel_all)
    monkeypatch.setattr(login, "cancel_all", cancel_all)
    monkeypatch.setattr(main, "elabftw_client", None)
    submitted = logged_in.post(LOGIN + "/finish", json={"handle": finishing_token, "code": USER_CODE})
    assert submitted.status_code == 202
    wait_for_file(pid.with_suffix(".code-received"))
    assert result(logged_in, finishing_token).json() == {"state": "waiting"}

    asyncio.run(main.shutdown_event())

    cancel_all.assert_called_once_with()
    assert not llm_registry._login_tokens and not llm_registry._login_results
    assert llm_registry._login_executor is llm_registry._poll_executor is None
    assert result(logged_in, finishing_token).status_code == 404
    assert result(logged_in, pending_token).status_code == 404
    assert_dead(pending_pid)
    assert_dead(finishing_pid)


@pytest.mark.parametrize("kind,claude_recovery", [
    pytest.param("chatgpt", False, id="chatgpt-retries"),
    pytest.param("claude", True, id="claude-short-finish-wait"),
    pytest.param("claude", False, id="claude-retries"),
])
def test_saved_login_after_first_status_timeout(logged_in, cli, kind, monkeypatch, claude_recovery):
    make, users = cli
    root, _, sign_in, _, _ = make(kind, mode="slow_status_once")
    monkeypatch.setattr(login, "LOGIN_STATUS_CHECK_TIMEOUT", 1)
    finish_results = []
    real_finish = login.finish

    def capture_finish(*args, **kwargs):
        status = real_finish(*args, **kwargs)
        finish_results.append(status)
        return status

    finish = Mock(side_effect=capture_finish)
    monkeypatch.setattr(login, "finish", finish)
    if claude_recovery:
        monkeypatch.setattr(login, "CLAUDE_FINISH_WAIT", 0.5)
    token = start(logged_in, kind).json()["handle"]
    with llm_registry._login_lock:
        entry = llm_registry._login_tokens[token]
    payload = {"handle": token, **({"code": USER_CODE} if kind == "claude" else {})}
    response = logged_in.post(LOGIN + "/finish", json=payload)
    assert response.status_code == 202 and response.json() == {"state": "waiting"}
    sign_in.touch()
    if kind == "chatgpt":
        assert entry.handle.proc.wait(timeout=5) == 0
        assert result(logged_in, token).json() == {"state": "waiting"}
        finish.assert_not_called()
    else:
        with llm_registry._start_condition:
            assert llm_registry._start_condition.wait_for(lambda: not entry.finishing, timeout=5)
            assert token not in llm_registry._login_results
        assert finish_results == [{"exists": True, "status": "waiting", "reason": None}]
        duplicate = logged_in.post(LOGIN + "/finish", json={**payload, "code": "other-code"})
        assert duplicate.status_code == 202 and duplicate.json() == {"state": "waiting"}
        finish.assert_called_once_with(entry.handle, USER_CODE, user=users[0])

    finished = result(logged_in, token).json()
    first_status = root / users[0] / kind / "first-status"
    assert_dead(int(first_status.read_text()))
    assert result(logged_in, token).json() == finished
    assert finished == {
        "state": "logged_in", "mouth_id": kind, "login": {"exists": True, "status": "logged_in"},
    }
    with closing(sqlite3.connect(logged_in.db_path)) as db:
        assert db.execute("SELECT public_id, mouth_id FROM llm_login_history").fetchall() == [(users[0], kind)]
    assert state(logged_in, kind).json()["status"] == "logged_in"


@pytest.mark.parametrize("outcome", ["nonzero", "deadline", "cancelled"])
def test_saved_login_when_child_exits_or_is_stopped(logged_in, cli, kind, monkeypatch, outcome):
    make, users = cli
    mode = "saved_then_nonzero" if outcome == "nonzero" else "saved_then_linger"
    if outcome == "deadline":
        timeout = "CLAUDE_LOGIN_TIMEOUT" if kind == "claude" else "CHATGPT_LOGIN_TIMEOUT"
        monkeypatch.setattr(login, timeout, 1)
    root, _, sign_in, pid, _ = make(kind, mode=mode)
    token = start(logged_in, kind).json()["handle"]
    with llm_registry._login_lock:
        handle = llm_registry._login_tokens[token].handle
    payload = {"handle": token, **({"code": USER_CODE} if kind == "claude" else {})}
    assert logged_in.post(LOGIN + "/finish", json=payload).status_code == 202
    sign_in.touch()
    wait_for_file(root / users[0] / kind / "logged-in")
    if outcome == "cancelled":
        assert logged_in.post(LOGIN + "/cancel", json={"handle": token}).status_code == 200
    finished = wait_for_result(logged_in, token).json()
    if outcome == "nonzero":
        assert handle.proc.returncode == 1
    else:
        assert handle.proc.returncode == -signal.SIGKILL
    assert result(logged_in, token).json() == finished
    if outcome == "cancelled":
        assert finished == {"state": "cancelled"}
    else:
        assert finished == {
            "state": "logged_in", "mouth_id": kind, "login": {"exists": True, "status": "logged_in"},
        }
    assert_dead(int(pid.read_text()))
    assert state(logged_in, kind).json()["status"] == "logged_in"


def test_silent_login_status_expires_as_unknown(logged_in, cli, monkeypatch):
    make, _ = cli
    make("claude", mode="silent_status")
    monkeypatch.setattr(login, "CLAUDE_LOGIN_TIMEOUT", 1)
    monkeypatch.setattr(login, "LOGIN_STATUS_CHECK_TIMEOUT", 0.1)
    token = start(logged_in, "claude").json()["handle"]
    payload = {"handle": token, "code": USER_CODE}
    assert logged_in.post(LOGIN + "/finish", json=payload).json() == {"state": "waiting"}
    assert result(logged_in, token).json() == {"state": "waiting"}
    finished = wait_for_result(logged_in, token).json()
    assert finished == {"state": "failed", "code": "login_state_unknown", "args": {}}
    assert result(logged_in, token).json() == finished


def test_chatgpt_can_poll_without_finish(logged_in, cli):
    make, _ = cli
    _, _, sign_in, _, _ = make("chatgpt")
    token = start(logged_in, "chatgpt").json()["handle"]
    assert result(logged_in, token).json() == {"state": "waiting"}
    sign_in.touch()
    assert wait_for_result(logged_in, token).json()["state"] == "logged_in"


def test_waiting_login_can_be_cancelled_from_another_session(logged_in, cli, kind, monkeypatch):
    make, users = cli
    _, _, _, pid, _ = make(kind, mode="linger")
    token = start(logged_in, kind).json()["handle"]
    process = int(pid.read_text())
    payload = {"handle": token, **({"code": USER_CODE} if kind == "claude" else {})}
    assert logged_in.post(LOGIN + "/finish", json=payload).status_code == 202
    if kind == "claude":
        wait_for_file(pid.with_suffix(".code-received"))
    with closing(TestClient(main.app, base_url="https://testserver")) as reopened, \
            closing(TestClient(main.app, base_url="https://testserver")) as other:
        assert reopened.post("/api/auth/login", json={
            "username": "alice", "password": "secret123456",
        }).status_code == 200
        register_and_login(other, "bob")
        users.append(public_id_for(logged_in, "bob"))
        assert "pending" not in state(other, kind).json()
        with monkeypatch.context() as patch:
            poll = Mock(wraps=login.poll)
            patch.setattr(login, "poll", poll)
            for response in (result(other, token), other.post(LOGIN + "/cancel", json={"handle": token})):
                assert response.status_code == 404 and response.json()["code"] == "login_handle_closed"
            poll.assert_not_called()
            assert result(reopened, token).json() == {"state": "waiting"}
            if kind == "chatgpt":
                poll.assert_called_once()
            else:
                poll.assert_not_called()
        recovered = state(reopened, kind)
        assert recovered.headers["Cache-Control"] == "no-store"
        pending = recovered.json()["pending"]
        timeout = login.CLAUDE_LOGIN_TIMEOUT if kind == "claude" else login.CHATGPT_LOGIN_TIMEOUT
        assert 0 < pending.pop("expires_in_ms") <= timeout * 1000
        expected = {"handle": token, "phase": "waiting", "kind": kind, "url": URL}
        if kind == "chatgpt":
            expected["code"] = DEVICE_CODE
        assert pending == expected
        assert reopened.post(LOGIN + "/cancel", json={"handle": token}).status_code == 200
        assert result(reopened, token).json() == {"state": "cancelled"}
        assert result(other, token).status_code == 404
        assert_dead(process)
        assert start(reopened, kind).status_code == 200


def test_login_result_expires(logged_in, cli, monkeypatch):
    make, _ = cli
    monkeypatch.setattr(llm_registry, "LOGIN_RESULT_TTL_SECONDS", 0.05)
    make("chatgpt")
    token = start(logged_in, "chatgpt").json()["handle"]
    assert logged_in.post(LOGIN + "/cancel", json={"handle": token}).status_code == 200
    deadline = time.monotonic() + 5
    while token in llm_registry._login_results and time.monotonic() < deadline:
        time.sleep(0.01)
    assert token not in llm_registry._login_results
    expired = result(logged_in, token)
    assert expired.status_code == 404 and expired.json()["code"] == "login_handle_closed"


def test_one_pending_login_per_mouth(logged_in, two_cli_mouths):
    for kind in ("claude", "chatgpt"):
        assert start(logged_in, kind).status_code == 200
        duplicate = start(logged_in, kind)
        assert duplicate.status_code == 409
        assert duplicate.json()["code"] == "login_in_progress"
    assert start(logged_in, "ollama").json()["code"] == "login_not_applicable"
    assert {entry.mouth_id for entry in llm_registry._login_tokens.values()} == {"claude", "chatgpt"}


def test_one_parallel_poll_per_user(logged_in, two_cli_mouths, monkeypatch):
    _, users = two_cli_mouths
    monkeypatch.setattr(llm_registry, "LOGIN_POLL_LIMIT", 2)
    monkeypatch.setattr(llm_registry, "_poll_slots", BoundedSemaphore(2))
    claude = start(logged_in, "claude").json()["handle"]
    chatgpt = start(logged_in, "chatgpt").json()["handle"]
    entered = {users[0]: Event()}
    release = Event()

    def slow_poll(handle, *, user):
        entered[user].set()
        assert release.wait(10)
        return {"exists": True, "status": "waiting"}

    monkeypatch.setattr(login, "poll", slow_poll)
    with closing(TestClient(main.app, base_url="https://testserver")) as other:
        register_and_login(other, "bob")
        users.append(public_id_for(logged_in, "bob"))
        entered[users[1]] = Event()
        bob = start(other, "chatgpt").json()["handle"]
        with ThreadPoolExecutor(max_workers=6) as requests:
            alice_poll = requests.submit(result, logged_in, claude)
            try:
                assert entered[users[0]].wait(5)
                duplicates = [requests.submit(result, logged_in, token)
                              for token in (chatgpt, claude, chatgpt, claude)]
                bob_poll = requests.submit(result, other, bob)
                for duplicate in duplicates:
                    response = duplicate.result(timeout=5)
                    assert response.status_code == 200 and response.json() == {"state": "waiting"}
                assert entered[users[1]].wait(5)
                assert not alice_poll.done() and not bob_poll.done()
            finally:
                release.set()
            for poll in (alice_poll, bob_poll):
                response = poll.result(timeout=5)
                assert response.status_code == 200 and response.json() == {"state": "waiting"}


def test_finish_limits_and_saturated_polls_leave_other_users_responsive(logged_in, two_cli_mouths, monkeypatch):
    _, users = two_cli_mouths
    credentials = [dict(logged_in.cookies)]
    with ExitStack() as stack:
        for i in range(llm_registry.LOGIN_FINISH_LIMIT):
            client = stack.enter_context(closing(TestClient(main.app, base_url="https://testserver")))
            username = f"waiting-{i}"
            register_and_login(client, username)
            users.append(public_id_for(logged_in, username))
            credentials.append(dict(client.cookies))

    entered, release = Event(), Event()
    checks = []

    def slow_poll(handle, *, user):
        checks.append(user)
        if len(checks) == llm_registry.LOGIN_POLL_LIMIT:
            entered.set()
        assert release.wait(10)
        return {"exists": True, "status": "waiting", "reason": None}

    monkeypatch.setattr(login, "poll", slow_poll)
    finish_claude = Mock(return_value={"exists": True, "status": "waiting", "reason": None})
    monkeypatch.setattr(login, "finish", finish_claude)

    async def exercise():
        # All requests share this event loop and its single default worker.
        asyncio.get_running_loop().set_default_executor(ThreadPoolExecutor(max_workers=1))
        async with httpx.AsyncClient(app=main.app, base_url="https://testserver") as client:
            async def begin(cookies, mouth="chatgpt"):
                response = await client.post(LOGIN + "/start", cookies=cookies, json={"mouth_id": mouth})
                assert response.status_code == 200, response.text
                return response.json()["handle"]

            async def finish(cookies, handle, code=None):
                return await client.post(LOGIN + "/finish", cookies=cookies, json={"handle": handle, "code": code})

            tokens = []
            for i, cookies in enumerate(credentials[:-1]):
                token = await begin(cookies, "claude" if i == 0 else "chatgpt")
                tokens.append(token)
                accepted = await finish(cookies, token, USER_CODE if i == 0 else None)
                assert accepted.status_code == 202 and accepted.json() == {"state": "waiting"}
                if i == 0:
                    with llm_registry._start_condition:
                        entry = llm_registry._login_tokens[token]
                        assert llm_registry._start_condition.wait_for(lambda: not entry.finishing, timeout=5)
                        assert token not in llm_registry._login_results
                    finish_claude.assert_called_once_with(entry.handle, USER_CODE, user=users[0])
                    second = await begin(cookies)
                    rejected = await finish(cookies, second)
                    assert rejected.status_code == 429 and rejected.json()["code"] == "login_busy"
            overflow = await begin(credentials[-1])
            with llm_registry._login_lock:
                # Simulate the component's final saved-state check at expiry.
                llm_registry._login_tokens[tokens[0]].deadline = time.monotonic()
            rejected = await finish(credentials[-1], overflow)
            assert rejected.status_code == 429 and rejected.json()["code"] == "login_busy"
            async def poll(index):
                return await client.get(LOGIN + "/result", cookies=credentials[index],
                                        params={"handle": tokens[index]})

            inflight = [asyncio.create_task(poll(i)) for i in range(llm_registry.LOGIN_POLL_LIMIT)]
            try:
                deadline = time.monotonic() + 5
                while not entered.is_set() and time.monotonic() < deadline:
                    await asyncio.sleep(0.01)
                assert entered.is_set()
                for index in (0, llm_registry.LOGIN_POLL_LIMIT):
                    response = await asyncio.wait_for(poll(index), timeout=2)
                    assert response.status_code == 200 and response.json() == {"state": "waiting"}
                for path in ("/api/llm/choices", "/api/llm/status"):
                    response = await asyncio.wait_for(client.get(path, cookies=credentials[-1]), timeout=3)
                    assert response.status_code == 200
                assert len(checks) == llm_registry.LOGIN_POLL_LIMIT
            finally:
                release.set()
                await asyncio.gather(*inflight)

    asyncio.run(exercise())


def test_uvicorn_sigterm_stops_login_while_waiting(logged_in, cli, tmp_path):
    make, _ = cli
    _, _, _, claude_pid_path, _ = make("claude", mode="linger")
    claude = llm_registry._registry.config["mouths"][-1]
    _, _, _, pid_path, _ = make("chatgpt")
    chatgpt = llm_registry._registry.config["mouths"][-1]
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    root = Path(__file__).resolve().parent.parent
    for source in root.glob("*.py"):
        shutil.copyfile(source, app_dir / source.name)
    shutil.copytree(root / "llm_mouths", app_dir / "llm_mouths",
                    ignore=shutil.ignore_patterns("__pycache__"))
    config_path = tmp_path / "llm.json"
    env = {k: v for k, v in os.environ.items() if not k.startswith("LLM_")}
    env.pop("ELABFTW_URL", None)
    env.update(LLM_CONFIG=str(config_path), LLM_LOGIN_ROOT=str(tmp_path / "native-homes"),
               SESSION_COOKIE_SECURE="false", ADMIN_VALIDATE="false")
    # JSON takes precedence over the short form, including login_root.
    config_path.write_text(json.dumps({
        "version": 1, "mouths": [claude, chatgpt], "login_root": env["LLM_LOGIN_ROOT"],
    }))
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        listener.listen()
        log_path = tmp_path / "uvicorn.log"
        with log_path.open("w") as output:
            process = subprocess.Popen(
                [sys.executable, "-c",
                 "import socket, sys, uvicorn; "
                 "uvicorn.Server(uvicorn.Config('main:app', loop='asyncio', http='h11')).run("
                 "sockets=[socket.socket(fileno=int(sys.argv[1]))])",
                 str(listener.fileno())],
                pass_fds=(listener.fileno(),), cwd=app_dir, env=env, stdout=output, stderr=subprocess.STDOUT,
            )
    try:
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=3, trust_env=False) as client:
            deadline = time.monotonic() + 10
            while True:
                assert process.poll() is None and time.monotonic() < deadline, log_path.read_text()
                try:
                    if client.get("/health", timeout=0.3).status_code == 200:
                        break
                except httpx.TransportError:
                    pass
                time.sleep(0.05)
            register_and_login(client, "native-inflight")
            started = start(client, "chatgpt")
            assert started.status_code == 200, started.text
            token = started.json()["handle"]
            pid = int(pid_path.read_text())
            os.kill(pid, 0)
            assert client.post(LOGIN + "/finish", json={"handle": token}).status_code == 202
            assert result(client, token).json() == {"state": "waiting"}
            register_and_login(client, "native-claude")
            started = start(client, "claude")
            assert started.status_code == 200, started.text
            token = started.json()["handle"]
            assert client.post(LOGIN + "/finish", json={"handle": token, "code": USER_CODE}).status_code == 202
            wait_for_file(claude_pid_path.with_suffix(".code-received"))
            assert result(client, token).json() == {"state": "waiting"}
            process.terminate()
            assert process.wait(timeout=5) == 0, log_path.read_text()
            for child_pid_path in (pid_path, claude_pid_path):
                assert_dead(int(child_pid_path.read_text()))
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)
        for child_pid_path in (pid_path, claude_pid_path):
            if child_pid_path.exists():
                with suppress(ProcessLookupError):
                    os.kill(int(child_pid_path.read_text()), signal.SIGKILL)


def test_shutdown_calls_component_without_pending_logins(monkeypatch):
    cancel_all = Mock()
    monkeypatch.setattr(login, "cancel_all", cancel_all)

    asyncio.run(llm_registry.cancel_all_logins())

    cancel_all.assert_called_once_with()


@pytest.mark.parametrize("error,code", [
    (RuntimeError("private error"), "login_failed"),
    (subprocess.TimeoutExpired(["/private/path"], 1), "login_timeout"),
])
def test_shutdown_continues_after_cancel_failure(monkeypatch, caplog, error, code):
    pending = llm_registry.PendingLogin("alice", "claude", "claude", object(), deadline=0)
    monkeypatch.setattr(llm_registry, "_login_tokens", {"first": pending})
    finish_pool, poll_pool = Mock(), Mock()
    monkeypatch.setattr(llm_registry, "_login_executor", finish_pool)
    monkeypatch.setattr(llm_registry, "_poll_executor", poll_pool)
    cancel_all = Mock(side_effect=error)
    monkeypatch.setattr(login, "cancel_all", cancel_all)
    service = Mock(close=AsyncMock())
    monkeypatch.setattr(main, "elabftw_client", service)

    asyncio.run(main.shutdown_event())

    assert not llm_registry._login_tokens
    cancel_all.assert_called_once_with()
    for pool in (finish_pool, poll_pool):
        pool.shutdown.assert_called_once_with(wait=False, cancel_futures=True)
    service.close.assert_awaited_once_with()
    warnings = [record.getMessage() for record in caplog.records if record.name == "llm_registry"]
    assert warnings == [f"LLM login cancel: code={code} mouth=claude"]


def test_A15_A17_A18_delete_account_removes_login_process_home_and_choice(bootstrap_admin, logged_in, cli):
    make, users = cli
    root, _, _, pid, _ = make("claude")
    alice_id = logged_in.get("/api/auth/me").json()["id"]
    assert logged_in.put("/api/llm/choice", json={"id": "ollama"}).status_code == 200
    old_cookie = logged_in.cookies.get("session_id")
    token = start(logged_in, "claude").json()["handle"]
    process = int(pid.read_text())
    assert (root / users[0] / "claude").is_dir()
    with closing(TestClient(main.app, base_url="https://testserver")) as other:
        register_and_login(other, "bob")
        users.append(public_id_for(logged_in, "bob"))
        bob_home = mark_logged_in(root, users[1], "claude")
        assert logged_in.request("DELETE", "/api/auth/me", json={"password": "secret123456"}).status_code == 200
        assert token not in llm_registry._login_tokens
        assert_dead(process)
        assert not (root / users[0]).exists() and bob_home.exists()
    # Delete Bob so the next account can reuse Alice's SQLite integer ID.
    other = TestClient(main.app, base_url="https://testserver")
    with closing(other):
        assert other.post("/api/auth/login", json={"username": "bob", "password": "secret123456"}).status_code == 200
        assert other.request("DELETE", "/api/auth/me", json={"password": "secret123456"}).status_code == 200
    assert register_and_login(logged_in, "replacement") == alice_id
    assert public_id_for(logged_in, "replacement") != users[0]
    assert logged_in.get("/api/llm/choices").json()["selected"] is None
    with closing(TestClient(main.app, base_url="https://testserver")) as stale:
        stale.cookies.set("session_id", old_cookie)
        assert stale.get("/api/llm/choices").status_code == 401


def login_history_rows(client):
    with closing(sqlite3.connect(client.db_path)) as db:
        return db.execute("SELECT public_id, mouth_id FROM llm_login_history").fetchall()


def test_failed_account_delete_allows_a_new_login(bootstrap_admin, logged_in, cli, monkeypatch, caplog):
    make, (user,) = cli
    make("claude")
    assert start(logged_in, "claude").status_code == 200
    execute = AsyncSession.execute

    async def fail_delete(session, statement, *args, **kwargs):
        if statement.is_delete and statement.table.name == "users":
            raise RuntimeError(f"private diagnostic {user} {USER_CODE}")
        return await execute(session, statement, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(AsyncSession, "execute", fail_delete)
        response = logged_in.request("DELETE", "/api/auth/me", json={"password": "secret123456"})
    assert response.status_code == 500
    assert logged_in.get("/api/auth/me").status_code == 200
    assert user not in llm_registry._retired_users
    assert start(logged_in, "claude").status_code == 200
    assert f"account_delete_failed user={user[:8]}" in caplog.text
    assert user not in caplog.text and USER_CODE not in caplog.text


@pytest.mark.parametrize("error_type,error_number", [(PermissionError, errno.EACCES), (OSError, errno.ENOTEMPTY)])
def test_A17_account_delete_keeps_account_when_files_cannot_be_removed(bootstrap_admin, logged_in, cli, monkeypatch, caplog, error_type, error_number):
    make, (user,) = cli
    root, *_ = make("claude")
    mark_logged_in(root, user, "claude")

    remove = shutil.rmtree

    def fail_remove(home, *args, **kwargs):
        if Path(home) == root / user:
            raise error_type(error_number, "private diagnostic", str(home))
        return remove(home, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(llm_registry.shutil, "rmtree", fail_remove)
        response = logged_in.request("DELETE", "/api/auth/me", json={"password": "secret123456"})
    assert response.status_code == 500
    assert logged_in.get("/api/auth/me").status_code == 200
    assert user not in llm_registry._retired_users
    assert f"login_purge_remove_failed user={user[:8]}" in caplog.text
    assert user not in caplog.text and "private diagnostic" not in caplog.text


@pytest.mark.parametrize("times_out", [False, True], ids=["drained", "timed-out"])
def test_A17_delete_account_waits_for_chat_without_blocking_other_logins(bootstrap_admin, logged_in, cli, monkeypatch, times_out):
    make, (user,) = cli
    root, *_ = make("claude")
    mark_logged_in(root, user, "claude")
    entered, release, purging = Event(), Event(), Event()
    purge = llm_registry.purge_user

    def signal_purge(public_id):
        purging.set()
        purge(public_id)

    def slow_chat(request, cancel, *, user):
        entered.set()
        assert release.wait(10)
        home = root / user / "claude"
        home.mkdir(parents=True, exist_ok=True)
        (home / "late-chat-write").touch()
        yield Chunk("error", code="backend_error")

    monkeypatch.setattr(llm_registry._registry.get("claude"), "stream", slow_chat)
    monkeypatch.setattr(llm_registry, "purge_user", signal_purge)
    if times_out:
        monkeypatch.setattr(llm_registry, "LOGIN_PURGE_TIMEOUT_SECONDS", 0.01)
    with ThreadPoolExecutor(max_workers=3) as requests, closing(TestClient(main.app, base_url="https://testserver")) as other:
        chat = requests.submit(logged_in.post, WORK[0][0], json=WORK[0][1])
        try:
            assert entered.wait(5)
            deletion = requests.submit(logged_in.request, "DELETE", "/api/auth/me", json={"password": "secret123456"})
            assert purging.wait(5)
            if times_out:
                assert deletion.result(timeout=5).status_code == 500
                assert (root / user).exists() and not chat.done()
                assert logged_in.get("/api/auth/me").status_code == 200
            else:
                refused = logged_in.post(WORK[0][0], json=WORK[0][1])
                assert refused.status_code == 401
                refused = start(logged_in, "claude")
                assert refused.status_code == 401
                owner_login = requests.submit(
                    other.post, "/api/auth/login", json={"username": "owner", "password": "secret123456"},
                )
                assert owner_login.result(timeout=3).status_code == 200
                assert not deletion.done()
        finally:
            release.set()
        assert chat.result(timeout=5).status_code == 502
        assert deletion.result(timeout=5).status_code == (500 if times_out else 200)
    assert (root / user).exists() is times_out
    assert user not in llm_registry._retired_users


def test_stale_authenticated_llm_requests_cannot_recreate_deleted_home(bootstrap_admin, logged_in, cli, monkeypatch):
    make, (user,) = cli
    root, *_ = make("claude")
    mark_logged_in(root, user, "claude")
    assert logged_in.request("DELETE", "/api/auth/me", json={"password": "secret123456"}).status_code == 200
    monkeypatch.setattr(main, "_llm_user", AsyncMock(return_value=SimpleNamespace(public_id=user, llm_choice="claude")))
    assert start(logged_in, "claude").status_code == 401
    assert logged_in.post(WORK[0][0], json=WORK[0][1]).status_code == 401
    assert state(logged_in, "claude").status_code == 401
    assert not (root / user).exists()


def test_A17_delete_account_waits_for_finish_and_poll(bootstrap_admin, logged_in, two_cli_mouths, monkeypatch):
    root, (user,) = two_cli_mouths
    claude = start(logged_in, "claude").json()["handle"]
    chatgpt = start(logged_in, "chatgpt").json()["handle"]
    record_login = main.auth.db_manager.record_llm_login_from_worker
    record_login(user, "claude")
    record_worker_login = Mock(wraps=record_login)
    monkeypatch.setattr(main.auth.db_manager, "record_llm_login_from_worker", record_worker_login)

    kinds = ("claude", "chatgpt")
    entered = {kind: Event() for kind in kinds}
    release = {kind: Event() for kind in kinds}
    cancelled = Event()
    cancelled_kinds = set()
    logout_observations = []
    original_cancel = login.cancel
    original_logout = login.logout

    def complete(kind):
        entered[kind].set()
        assert release[kind].wait(10)
        assert cancelled.is_set()
        (root / user / kind / "late-worker-write").touch()
        return {"exists": True, "status": "logged_in"}

    def cancel(handle):
        original_cancel(handle)
        cancelled_kinds.add(handle.mouth_id)
        if cancelled_kinds == set(kinds):
            cancelled.set()

    def logout(config, public_id, mouth_id, **kwargs):
        writes = [(root / user / kind / "late-worker-write").exists() for kind in kinds]
        logout_observations.append((writes, login_history_rows(logged_in)))
        return original_logout(config, public_id, mouth_id, **kwargs)

    checked_logout = Mock(side_effect=logout)
    monkeypatch.setattr(login, "finish", lambda *args, **kwargs: complete("claude"))
    monkeypatch.setattr(login, "poll", lambda *args, **kwargs: complete("chatgpt"))
    monkeypatch.setattr(login, "cancel", cancel)
    monkeypatch.setattr(login, "logout", checked_logout)
    assert logged_in.post(LOGIN + "/finish", json={"handle": claude, "code": USER_CODE}).status_code == 202
    with ThreadPoolExecutor(max_workers=2) as requests:
        poll = requests.submit(result, logged_in, chatgpt)
        try:
            assert all(event.wait(5) for event in entered.values())
            deletion = requests.submit(logged_in.request, "DELETE", "/api/auth/me", json={"password": "secret123456"})
            assert cancelled.wait(5)
            checked_logout.assert_not_called()
            release["chatgpt"].set()
            assert poll.result(timeout=5).status_code == 404
            assert (root / user).exists()
            checked_logout.assert_not_called()
            release["claude"].set()
            assert deletion.result(timeout=5).status_code == 200
        finally:
            for event in release.values():
                event.set()

    assert checked_logout.call_count == 2
    assert logout_observations == [([True, True], [(user, "claude")])] * 2
    record_worker_login.assert_not_called()
    # The SQL owner check also protects a callback that already passed the registry check.
    record_login(user, "chatgpt")
    assert login_history_rows(logged_in) == []
    assert not (root / user).exists()
    assert user not in llm_registry._retired_users


@pytest.mark.parametrize("error", [
    login.LoginError("private code"),
    ConfigError("private configuration"),
    subprocess.TimeoutExpired(["/private/path"], 1),
    RuntimeError("private error"),
])
def test_delete_account_continues_after_login_cancel_error(bootstrap_admin, logged_in, cli, monkeypatch, caplog, error):
    make, (user,) = cli
    root, capture, *_ = make("claude")
    assert start(logged_in, "claude").status_code == 200
    (root / user / "claude" / "logged-in").touch()
    main.auth.db_manager.record_llm_login_from_worker(user, "claude")
    original_cancel = login.cancel

    def cancel_then_fail(handle):
        original_cancel(handle)
        raise error

    monkeypatch.setattr(login, "cancel", cancel_then_fail)
    response = logged_in.request("DELETE", "/api/auth/me", json={"password": "secret123456"})

    assert response.status_code == 200
    assert capture.with_suffix(".logout").exists()
    assert not (root / user).exists()
    assert login_history_rows(logged_in) == []
    warnings = [record.getMessage() for record in caplog.records if record.name == "llm_registry"]
    assert warnings == [f"login_purge_cancel_failed mouth=claude user={user[:8]}"]


def test_A17_delete_account_preserves_account_after_poll_timeout(bootstrap_admin, logged_in, cli, monkeypatch, caplog):
    make, (user,) = cli
    root, *_ = make("chatgpt")
    token = start(logged_in, "chatgpt").json()["handle"]
    main.auth.db_manager.record_llm_login_from_worker(user, "chatgpt")
    entered, release = Event(), Event()
    record_login = Mock(wraps=main.auth.db_manager.record_llm_login_from_worker)
    monkeypatch.setattr(main.auth.db_manager, "record_llm_login_from_worker", record_login)
    monkeypatch.setattr(llm_registry, "LOGIN_PURGE_TIMEOUT_SECONDS", 0.01)

    def slow_poll(handle, *, user):
        entered.set()
        assert release.wait(10)
        home = root / user / "chatgpt"
        home.mkdir(parents=True, exist_ok=True)
        (home / "late-worker-write").touch()
        return {"exists": True, "status": "logged_in"}

    monkeypatch.setattr(login, "poll", slow_poll)
    with ThreadPoolExecutor(max_workers=2) as requests:
        poll = requests.submit(result, logged_in, token)
        try:
            assert entered.wait(5)
            deletion = requests.submit(logged_in.request, "DELETE", "/api/auth/me", json={"password": "secret123456"})
            assert deletion.result(timeout=5).status_code == 500
            assert not poll.done()
            assert (root / user).exists()
            assert login_history_rows(logged_in) == [(user, "chatgpt")]
        finally:
            release.set()
        assert poll.result(timeout=5).status_code == 404
    record_login.assert_not_called()
    assert (root / user).exists()
    warnings = [record.getMessage() for record in caplog.records if record.name == "llm_registry"]
    assert warnings == [f"login_purge_timeout mouth=chatgpt user={user[:8]}"]


def test_purge_unlinks_alias_without_touching_its_target(logged_in, cli, tmp_path):
    make, users = cli
    root, *_ = make("claude")
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    link = root / users[0]
    link.symlink_to(outside, target_is_directory=True)
    llm_registry.purge_user(users[0])
    assert outside.is_dir() and not link.is_symlink()


@pytest.mark.parametrize("mode,code", [
    ("ok", None), ("logout_failed", "logout_failed"), ("logout_timeout", "logout_timeout"),
    ("logout_exception", "logout_failed"),
])
def test_delete_account_logs_out_before_removing_home(bootstrap_admin, logged_in, cli, kind, mode, code, caplog):
    make, users = cli
    root, capture, *_ = make(kind, mode=mode)
    home = mark_logged_in(root, users[0], kind)

    response = logged_in.request("DELETE", "/api/auth/me", json={"password": "secret123456"})

    assert response.status_code == 200
    assert logged_in.get("/api/auth/me").status_code == 401
    assert not home.parent.exists()
    if mode in ("ok", "logout_failed"):
        args = ["auth", "logout"] if kind == "claude" else ["logout", *CODEX_AUTH_ARGS]
        assert json.loads(capture.with_suffix(".logout").read_text()) == {
            "args": args, "home": str(home), "logged_in": True,
        }
    warnings = [record.getMessage() for record in caplog.records if record.name == "llm_registry"]
    assert warnings == ([f"LLM logout: code={code} mouth={kind} user={users[0][:8]}"] if code else [])
    assert "private logout diagnostic" not in caplog.text


def test_delete_account_without_login_mouth_skips_logout(bootstrap_admin, logged_in, configure_llm, monkeypatch):
    registry = configure_llm()
    user = public_id_for(logged_in, "alice")
    home = Path(registry.login_root) / user
    home.mkdir(parents=True)

    def unexpected(*args, **kwargs):
        pytest.fail("Logout was called for an Ollama mouth")

    monkeypatch.setattr(login, "logout", unexpected)
    response = logged_in.request("DELETE", "/api/auth/me", json={"password": "secret123456"})
    assert response.status_code == 200
    assert not home.exists()


def test_single_question_has_no_cli_headings_in_english_ui(logged_in, cli, kind):
    make, users = cli
    root, capture, *_ = make(kind)
    mark_logged_in(root, users[0], kind)
    endpoint, payload = WORK[0]
    response = logged_in.post(endpoint, json={**payload, "ui_lang": "en"})
    assert response.status_code == 200
    stdin = json.loads(capture.read_text())["stdin"]
    assert "# 指示" not in stdin and "利用者: " not in stdin
    if kind == "claude":
        assert json.loads(stdin)["message"]["content"][-1]["text"] == payload["question"]
    else:
        rules, separator, question = stdin.partition("\n\n---\n")
        assert rules == llm_registry.SYSTEM_RULES and separator
        assert question.lstrip("\n") == payload["question"]


def test_A15_A18_cli_actions_use_only_requesting_users_home(logged_in, cli, kind, monkeypatch, tmp_path):
    make, users = cli
    root, capture, _, _, calls = make(kind, structured=True)
    alice = mark_logged_in(root, users[0], kind)
    with closing(TestClient(main.app, base_url="https://testserver")) as other:
        register_and_login(other, "bob")
        users.append(public_id_for(logged_in, "bob"))
        bob = mark_logged_in(root, users[1], kind)
    monkeypatch.setenv("OPENAI_API_KEY", "private-api-key")
    monkeypatch.setenv("HOME", str(bob))
    question = '@/etc/passwd @"example file" @~/x'
    for endpoint, payload in WORK:
        response = logged_in.post(endpoint, json={**payload, "question": question, "model": "ignored"})
        assert response.status_code == 200
        data = response.json()
        assert data["mouth_id"] == kind and data["label"] == "Test CLI"
        if kind == "claude":
            assert (data["model"], data["model_source"]) == ("reported-model", "reported")
        else:
            assert (data["model"], data["model_source"]) == ("configured-model", "requested")
        if endpoint.endswith("/ask"):
            assert data["answer"] == ANSWER
        else:
            assert data["data"] == json.loads(ANSWER)
        record = json.loads(capture.read_text())
        expected_home = tmp_path / "os-home" if kind == "claude" and sys.platform == "darwin" else alice
        assert record["env"]["HOME"] == str(expected_home)
        assert record["env"]["XDG_CONFIG_HOME"] == str(alice / ".config")
        assert "OPENAI_API_KEY" not in record["env"]
        assert "ignored" not in record["args"]
        assert "--json-schema" not in record["args"] and "--output-schema" not in record["args"]
        assert question not in " ".join(record["args"])
        assert IMAGE not in " ".join(record["args"])
        assert not Path(record["cwd"]).exists()
        if kind == "claude":
            assert record["env"]["CLAUDE_CONFIG_DIR"] == str(alice)
            assert record["env"]["ANTHROPIC_CONFIG_DIR"] == str(alice / ".config" / "anthropic")
            content = json.loads(record["stdin"])["message"]["content"]
            assert content[0]["source"] == {"type": "base64", "media_type": "image/png", "data": IMAGE}
            if endpoint.endswith("/ask"):
                assert content[-1]["text"] == question
        else:
            assert record["env"]["CODEX_HOME"] == str(alice)
            assert "ANTHROPIC_CONFIG_DIR" not in record["env"]
            assert record["args"][:3] == ["exec", *CODEX_AUTH_ARGS]
            path, data, permissions = record["files"][0]
            assert data == PNG.hex() and permissions == 0o600
            assert not Path(path).parent.exists()
            if endpoint.endswith("/ask"):
                assert record["stdin"].rstrip().endswith("\n" + question)
    # choices and the component's own streaming preflight both check sign-in.
    assert calls == [str(alice)] * (2 * len(WORK))


def test_cli_model_flags_and_response_provenance(logged_in, cli, kind):
    make, users = cli
    root, capture, *_ = make(kind, model_choices=["configured-model", "selected-model"])
    mark_logged_in(root, users[0], kind)
    flag = "--model" if kind == "claude" else "-m"
    for selection in (None, "selected-model"):
        if selection is not None:
            assert logged_in.put(MODEL, json={"mouth_id": kind, "model": selection}).status_code == 200
        expected = selection or "configured-model"
        for endpoint, payload in WORK:
            response = logged_in.post(endpoint, json=payload)
            assert response.status_code == 200, response.json()
            args = json.loads(capture.read_text())["args"]
            assert args[args.index(flag) + 1] == expected
            data = response.json()
            assert (data["model"], data["model_source"]) == (
                ("reported-model", "reported") if kind == "claude" else (expected, "requested")
            )


@pytest.mark.parametrize("field,value", [
    ("tools", ["Read"]), ("mcp_servers", [{}]), ("skills", ["skill"]),
    ("slash_commands", ["help"]), ("cwd", "/wrong-directory"),
])
def test_claude_rejects_unsafe_init(logged_in, cli, field, value):
    make, users = cli
    root, capture, *_ = make("claude", mode="unsafe_init", extra={field: value})
    mark_logged_in(root, users[0], "claude")
    response = logged_in.post(WORK[0][0], json=WORK[0][1])
    assert response.status_code == 502 and response.json()["code"] == "user_config_loaded"
    assert not Path(json.loads(capture.read_text())["cwd"]).exists()


@pytest.mark.parametrize("message,status,code", [
    ("Not logged in", 409, "login_expired"),
    ("Rate limit reached", 502, "quota_exceeded"),
    ("Private backend failure", 502, "backend_error"),
])
def test_claude_classifies_provider_errors(logged_in, cli, message, status, code, caplog):
    make, users = cli
    root, *_ = make("claude", mode="provider_error", extra=message)
    mark_logged_in(root, users[0], "claude")
    response = logged_in.post(WORK[0][0], json=WORK[0][1])
    assert response.status_code == status and response.json()["code"] == code
    assert message not in response.text and message not in caplog.text


def test_cli_accepts_twenty_images(logged_in, cli, kind):
    make, users = cli
    root, capture, *_ = make(kind)
    mark_logged_in(root, users[0], kind)
    response = logged_in.post(WORK[0][0], json={**WORK[0][1], "images": [IMAGE] * 20})
    assert response.status_code == 200
    record = json.loads(capture.read_text())
    if kind == "claude":
        assert len(json.loads(record["stdin"])["message"]["content"]) == 21
    else:
        assert len(record["files"]) == 20
        assert all(not Path(path).parent.exists() for path, *_ in record["files"])


@pytest.mark.parametrize("mode,code", [
    ("tool", "tool_attempted"), ("missing_init", "user_config_loaded"), ("timeout", "timeout"),
])
def test_cli_errors_return_safe_codes(logged_in, cli, kind, mode, code, monkeypatch, caplog):
    make, users = cli
    root, capture, *_ = make(kind, mode=mode)
    mark_logged_in(root, users[0], kind)
    if mode == "timeout":
        monkeypatch.setattr(llm_registry, "REQUEST_TIMEOUT_SECONDS", 2)
    response = logged_in.post(WORK[0][0], json={**WORK[0][1], "question": USER_CODE})
    assert response.status_code == 502
    assert response.json() == {"detail": "LLM request failed", "code": code, "args": {}}
    assert USER_CODE not in caplog.text and USER_CODE not in response.text
    assert not Path(json.loads(capture.read_text())["cwd"]).exists()


@pytest.mark.parametrize("count,tokens,status,check", [
    (0, 14000, 502, None), (0, 100, 200, "checked"), (1, 50000, 200, "skipped_images"),
])
def test_codex_input_budget_checks_only_text_requests(logged_in, cli, monkeypatch, count, tokens, status, check):
    make, users = cli
    root, *_ = make("chatgpt", mode="usage", extra=tokens)
    mark_logged_in(root, users[0], "chatgpt")
    astream = llm_registry.astream
    checks = []

    async def capture_done_meta(*args, **kwargs):
        async with aclosing(astream(*args, **kwargs)) as stream:
            async for chunk in stream:
                if chunk.kind == "done":
                    checks.append(chunk.meta["input_token_check"])
                yield chunk

    monkeypatch.setattr(llm_registry, "astream", capture_done_meta)
    response = logged_in.post(WORK[0][0], json={"question": "q", "images": [IMAGE] * count})
    assert response.status_code == status
    assert checks == ([check] if check else [])
    if status == 502:
        assert response.json()["code"] == "user_config_loaded"


@pytest.mark.parametrize("signature,mime", [
    (PNG, "image/png"), (b"\xff\xd8\xfftest", "image/jpeg"),
    (b"GIF87atest", "image/gif"), (b"GIF89atest", "image/gif"),
    (b"RIFFxxxxWEBPtest", "image/webp"),
])
def test_image_signatures_and_base64_whitespace(signature, mime):
    encoded = base64.b64encode(signature).decode()
    image = llm_registry._image(" \n" + encoded + "\t")
    assert image.mime == mime and image.data == signature
