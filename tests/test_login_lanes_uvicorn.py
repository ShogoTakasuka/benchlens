"""Login flood scenes against a real uvicorn process (own temporary copy, database and keys)."""

from contextlib import contextmanager
from pathlib import Path
from threading import Event, Thread
from time import monotonic, sleep
import os
import shutil
import socket
import subprocess
import sys

import httpx
import pytest

PASSWORD = "correct-password-1"
LIMIT_SECONDS = 5


@contextmanager
def running_app(tmp_path):
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    root = Path(__file__).resolve().parent.parent
    for source in root.glob("*.py"):
        shutil.copyfile(source, app_dir / source.name)
    shutil.copytree(root / "llm_mouths", app_dir / "llm_mouths", ignore=shutil.ignore_patterns("__pycache__"))
    env = {k: v for k, v in os.environ.items() if not k.startswith("LLM_")}
    env.pop("ELABFTW_URL", None)
    env.update(JWT_SECRET="flood-test-secret-0123456789abcdef", SESSION_COOKIE_SECURE="false", ADMIN_VALIDATE="false")
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        listener.listen()
        log_path = tmp_path / "uvicorn.log"
        with log_path.open("w") as output:
            process = subprocess.Popen(
                [sys.executable, "-c",
                 "import socket, sys, uvicorn; "
                 "uvicorn.Server(uvicorn.Config('main:app', log_level='warning', loop='asyncio', http='h11')).run("
                 "sockets=[socket.socket(fileno=int(sys.argv[1]))])",
                 str(listener.fileno())],
                pass_fds=(listener.fileno(),), cwd=app_dir, env=env, stdout=output, stderr=subprocess.STDOUT,
            )
    base = f"http://127.0.0.1:{port}"
    try:
        deadline = monotonic() + 15
        while True:
            assert process.poll() is None and monotonic() < deadline, log_path.read_text()
            try:
                if httpx.get(base + "/health", timeout=0.3).status_code == 200:
                    break
            except httpx.TransportError:
                pass
            sleep(0.05)
        yield base
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


def browser(base, device=None, reuse=False):
    # Measured users open a new connection for every request: a connection kept idle while the machine is busy is
    # closed by the server. Load clients reuse theirs, or they would use up the local ports of the machine.
    client = httpx.Client(base_url=base, timeout=60, trust_env=False,
                          limits=httpx.Limits(max_keepalive_connections=1 if reuse else 0))
    if device:
        client.cookies.set("login_device", device)
    return client


def auth(client, path, **json):
    return client.post("/api/auth/" + path, json=json)


def register(base, name):
    with browser(base) as client:
        return auth(client, "register", username=name, password=PASSWORD)


def sign_in(base, name, password=PASSWORD, device=None):
    client = browser(base, device)
    while True:
        response = auth(client, "login", username=name, password=password)
        if response.status_code != 429:
            return client, response
        sleep(1)


def collect_devices(base, name, count):
    devices = []
    for _ in range(count):
        client, response = sign_in(base, name)
        assert response.status_code == 200, response.text
        devices.append(client.cookies.get("login_device"))
        client.close()
    return devices


def timed(results, label, call):
    started = monotonic()
    response = call()
    results.setdefault(label, []).append((response.status_code, round(monotonic() - started, 2)))
    return response


def assert_all_pass_fast(results):
    slow = {label: rows for label, rows in results.items()
            if any(status != 200 or seconds >= LIMIT_SECONDS for status, seconds in rows)}
    assert not slow, results


def test_5_recognized_device_flood_does_not_stall_other_users(tmp_path):
    with running_app(tmp_path) as base:
        assert register(base, "admin0").status_code == 200
        assert register(base, "loader").status_code == 200
        assert register(base, "victim").status_code == 200
        devices = collect_devices(base, "loader", 20)
        victim_device = collect_devices(base, "victim", 1)[0]
        victim, response = sign_in(base, "victim", device=victim_device)
        assert response.status_code == 200
        stop = Event()

        def load(device):
            with browser(base, device, reuse=True) as client:
                while not stop.is_set():
                    try:
                        refused = auth(client, "login", username="loader", password=PASSWORD).status_code == 429
                    except httpx.HTTPError:
                        refused = True
                    if refused:
                        # A refused client backs off. Otherwise the test measures the request rate
                        # one process can answer, not whether the bcrypt lanes protect other users.
                        sleep(2)

        threads = [Thread(target=load, args=(device,), daemon=True) for device in devices for _ in range(5)]
        try:
            for thread in threads:
                thread.start()
            sleep(4)
            results = {}
            password = PASSWORD
            for turn in range(6):
                def device_login():
                    client = browser(base, victim_device)
                    try:
                        return auth(client, "login", username="victim", password=password)
                    finally:
                        client.close()

                timed(results, "known device login", device_login)
                timed(results, "read account", lambda: victim.get("/api/auth/me"))
                new_password = f"changed-password-{turn}x"
                changed = timed(results, "change password", lambda: victim.patch(
                    "/api/auth/me", json={"current_password": password, "password": new_password}))
                if changed.status_code == 200:
                    password = new_password
                timed(results, "register", lambda: register(base, f"newcomer{turn}"))
        finally:
            stop.set()
            for thread in threads:
                thread.join(timeout=70)
        assert_all_pass_fast(results)


def test_1_anonymous_login_flood_does_not_block_registration_and_password_change(tmp_path):
    with running_app(tmp_path) as base:
        assert register(base, "admin0").status_code == 200
        assert register(base, "victim").status_code == 200
        victim, response = sign_in(base, "victim")
        assert response.status_code == 200
        device = victim.cookies.get("login_device")
        stop = Event()

        def flood(index):
            with browser(base, reuse=True) as client:
                number = 0
                while not stop.is_set():
                    try:
                        auth(client, "login", username=f"nobody{index}-{number}", password="wrong-password-x")
                    except httpx.HTTPError:
                        pass
                    number += 1

        threads = [Thread(target=flood, args=(index,), daemon=True) for index in range(40)]
        try:
            for thread in threads:
                thread.start()
            sleep(3)
            results = {}
            password = PASSWORD
            for turn in range(8):
                new_password = f"changed-password-{turn}y"
                changed = timed(results, "change password", lambda: victim.patch(
                    "/api/auth/me", json={"current_password": password, "password": new_password}))
                if changed.status_code == 200:
                    password = new_password
                timed(results, "register", lambda: register(base, f"newcomer{turn}"))

                def device_login():
                    client = browser(base, device)
                    try:
                        return auth(client, "login", username="victim", password=password)
                    finally:
                        client.close()

                timed(results, "known device login", device_login)
        finally:
            stop.set()
            for thread in threads:
                thread.join(timeout=70)
        assert_all_pass_fast(results)
