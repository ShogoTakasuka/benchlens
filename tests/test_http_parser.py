"""Check the documented HTTP parser and its header buffer limit."""

from http.client import HTTPResponse, RemoteDisconnected
import json
from pathlib import Path
import re
import socket
import subprocess
import sys
from time import monotonic, sleep

import httpx

from test_request_limits import isolated_app


ROOT = Path(__file__).resolve().parent.parent
START_SERVER = """
import socket
import sys
import uvicorn

uvicorn.Server(uvicorn.Config('main:app', http='h11', loop='asyncio')).run(
    sockets=[socket.socket(fileno=int(sys.argv[1]))],
)
"""


def test_startup_uses_pinned_h11():
    cmd_line = (ROOT / "Dockerfile").read_text(encoding="utf-8").strip().splitlines()[-1]
    assert cmd_line.startswith("CMD ")
    command = json.loads(cmd_line.removeprefix("CMD "))
    assert command[:2] == ["uvicorn", "main:app"]
    parser_arg = command.index("--http")
    assert command[parser_arg + 1] == "h11"

    main = (ROOT / "main.py").read_text(encoding="utf-8")
    assert re.search(r'uvicorn\.run\([^)]*\bhttp="h11"', main)
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert re.search(r"^uvicorn main:app .*--http h11\b", readme, re.M)
    deploy = (ROOT / "DEPLOY.md").read_text(encoding="utf-8")
    assert deploy.count("`--http h11`") >= 2
    requirements = (ROOT / "requirements.txt").read_text(encoding="utf-8")
    assert "h11==0.16.0" in requirements.splitlines()


def test_h11_rejects_oversized_header_and_keeps_serving(tmp_path):
    app_dir, env = isolated_app(tmp_path)
    home = tmp_path / "home"
    home.mkdir()
    env.update(HOME=str(home), LLM_LOGIN_ROOT=str(home / "llm-homes"))
    log_path = tmp_path / "uvicorn.log"
    with socket.socket() as listener, log_path.open("w") as log:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        listener.listen()
        fd = listener.fileno()
        process = subprocess.Popen(
            [sys.executable, "-c", START_SERVER, str(fd)],
            pass_fds=(fd,), cwd=app_dir, env=env, stdout=log, stderr=subprocess.STDOUT,
        )

    url = f"http://127.0.0.1:{port}/api/config"
    try:
        deadline = monotonic() + 15
        while True:
            assert process.poll() is None and monotonic() < deadline, log_path.read_text()
            try:
                if httpx.get(url, timeout=0.3, trust_env=False).status_code == 200:
                    break
            except httpx.TransportError:
                pass
            sleep(0.05)

        with socket.create_connection(("127.0.0.1", port), timeout=5) as sock:
            # Leave the header block open so the parser must apply its buffer limit.
            request = f"GET /api/config HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\na: ".encode("ascii")
            try:
                sock.sendall(request + b"x" * (70 * 1024))
                with HTTPResponse(sock) as response:
                    response.begin()
                    assert 400 <= response.status < 500
            except (BrokenPipeError, ConnectionResetError, RemoteDisconnected):
                pass

        assert httpx.get(url, timeout=5, trust_env=False).status_code == 200
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


def test_content_length_with_transfer_encoding_is_refused_and_connection_closed(tmp_path):
    app_dir, env = isolated_app(tmp_path)
    home = tmp_path / "home"
    home.mkdir()
    env.update(HOME=str(home), LLM_LOGIN_ROOT=str(home / "llm-homes"))
    log_path = tmp_path / "uvicorn.log"
    with socket.socket() as listener, log_path.open("w") as log:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        listener.listen()
        fd = listener.fileno()
        process = subprocess.Popen(
            [sys.executable, "-c", START_SERVER, str(fd)],
            pass_fds=(fd,), cwd=app_dir, env=env, stdout=log, stderr=subprocess.STDOUT,
        )

    url = f"http://127.0.0.1:{port}/api/config"
    try:
        deadline = monotonic() + 15
        while True:
            assert process.poll() is None and monotonic() < deadline, log_path.read_text()
            try:
                if httpx.get(url, timeout=0.3, trust_env=False).status_code == 200:
                    break
            except httpx.TransportError:
                pass
            sleep(0.05)

        # Both length forms, then a GET on the same connection (smuggling shape).
        first = (
            f"POST /api/auth/login HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n"
            "Content-Length: 4\r\nTransfer-Encoding: chunked\r\n"
            "Content-Type: application/json\r\n\r\n0\r\n\r\n"
        )
        second = f"GET /api/config?smug=S1 HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n\r\n"
        with socket.create_connection(("127.0.0.1", port), timeout=5) as sock:
            sock.sendall((first + second).encode("ascii"))
            data = b""
            while True:
                part = sock.recv(65536)
                if not part:
                    break
                data += part
        head = data.split(b"\r\n\r\n", 1)[0].lower()
        assert data.startswith(b"HTTP/1.1 400 ")
        assert b"connection: close" in head
        assert b"x-content-type-options: nosniff" in head
        assert data.count(b"HTTP/1.1 ") == 1

        # Single forms still work on the same server.
        assert httpx.get(url, timeout=5, trust_env=False).status_code == 200
        response = httpx.post(
            f"http://127.0.0.1:{port}/api/auth/login", content=b"{}", timeout=5, trust_env=False,
        )
        assert response.status_code != 400 or response.json().get("code") != "ambiguous_length"
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
