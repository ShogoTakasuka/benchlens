"""Request body limits over HTTP against an isolated Uvicorn process."""

from contextlib import contextmanager
from http.client import HTTPResponse, RemoteDisconnected
import json
from select import select
import socket
import subprocess
import sys
from threading import Thread
from time import monotonic, sleep
from urllib.parse import quote

import httpx
import pytest

from request_limits import MIB, OTHER_BODY_LIMIT
from test_request_limits import assert_error, isolated_app


def _start_sink():
    """Listen as an eLabFTW server that reads what it gets and never answers.

    The relay connects before it reads the upload, so the server has to accept
    the connection before the size limit or the idle limit can be reached."""
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(64)

    def drain(connection):
        with connection:
            try:
                while connection.recv(65536):
                    pass
            except OSError:
                pass

    def accept():
        while True:
            connection, _ = listener.accept()
            Thread(target=drain, args=(connection,), daemon=True).start()

    Thread(target=accept, daemon=True).start()
    return f"http://127.0.0.1:{listener.getsockname()[1]}"


UPSTREAM = _start_sink()
RELAY_PATH = f"/api/proxy/{quote(UPSTREAM, safe='')}/api/v2/experiments"
LOGIN_PATH = "/api/auth/login"
CREDENTIALS = {"username": "test-owner", "password": "test-password-12345"}
IDLE_SECONDS = 2.0
BLOCK = b"x" * MIB

START_SERVER = """
import socket
import sys
from io import BytesIO
from pathlib import Path

import request_limits
request_limits.RECEIVE_IDLE_SECONDS = 2.0
request_limits.SEND_IDLE_SECONDS = 2.0

import uvicorn
import main

main.llm_registry.configure(
    {
        "version": 1,
        "login_root": str(Path.cwd() / "llm-homes"),
        "default": "ollama",
        "mouths": [{"id": "ollama", "kind": "ollama", "label": "Ollama",
                    "base_url": "http://ollama.test:11434", "model": "test-model"}],
    },
    openers={"ollama": lambda request, timeout: BytesIO(b'{"models": []}')},
)
uvicorn.Server(uvicorn.Config('main:app', log_level='warning', loop='asyncio', http='h11')).run(
    sockets=[socket.socket(fileno=int(sys.argv[1]))],
)
"""


@contextmanager
def running_app(tmp_path):
    app_dir, env = isolated_app(tmp_path)
    env.update(
        PROXY_ALLOWED_HOSTS=UPSTREAM, PROXY_MAX_BODY_MIB="1",
        SESSION_COOKIE_SECURE="false", ADMIN_VALIDATE="false",
    )
    log_path = tmp_path / "uvicorn.log"
    with socket.socket() as listener, log_path.open("w") as output:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        listener.listen()
        process = subprocess.Popen(
            [sys.executable, "-c", START_SERVER, str(listener.fileno())],
            pass_fds=(listener.fileno(),), cwd=app_dir, env=env, stdout=output, stderr=subprocess.STDOUT,
        )

    try:
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=5, trust_env=False) as browser:
            deadline = monotonic() + 15
            while True:
                assert process.poll() is None and monotonic() < deadline, log_path.read_text()
                try:
                    if browser.get("/health", timeout=0.3).status_code == 200:
                        break
                except httpx.TransportError:
                    pass
                sleep(0.05)
            yield browser, port, process.pid
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


def sign_in(browser):
    for path in ("/api/auth/register", LOGIN_PATH):
        response = browser.post(path, json=CREDENTIALS)
        assert response.status_code == 200, response.text


def connect_profile(browser):
    response = browser.post("/api/profiles", json={
        "name": "Loopback", "server_url": UPSTREAM, "api_key": "test-key",
    })
    assert response.status_code == 200, response.text
    response = browser.post(f"/api/profiles/{response.json()['id']}/connect")
    assert response.status_code == 200, response.text


def cookie_header(browser):
    return "; ".join(f"{name}={value}" for name, value in browser.cookies.items())


def send_headers(sock, port, path, *, length=None, cookie=""):
    framing = "Transfer-Encoding: chunked" if length is None else f"Content-Length: {length}"
    headers = [
        f"POST {path} HTTP/1.1",
        f"Host: 127.0.0.1:{port}",
        f"Content-Type: {'application/octet-stream' if path == RELAY_PATH else 'application/json'}",
        framing,
    ]
    if cookie:
        headers.append(f"Cookie: {cookie}")
    sock.sendall(("\r\n".join(headers) + "\r\n\r\n").encode("ascii"))


def read_response(sock):
    with HTTPResponse(sock) as response:
        response.begin()
        return response.status, {name.lower(): value for name, value in response.getheaders()}, response.read()


def assert_reply(reply, status, code, args=None):
    assert reply is not None, "Server closed before an HTTP response was available"
    actual_status, headers, body = reply
    assert actual_status == status, (actual_status, body)
    assert_error(json.loads(body), code, args)
    return headers


def rss_kib(pid):
    try:
        with open(f"/proc/{pid}/status", encoding="utf-8", errors="replace") as status:
            for line in status:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1])
    except FileNotFoundError:
        pass
    else:
        raise ValueError(f"Missing VmRSS in /proc/{pid}/status")

    result = subprocess.run(
        ["ps", "-o", "rss=", "-p", str(pid)],
        check=True, capture_output=True, text=True, timeout=5,
    )
    return int(result.stdout.strip())


def upload_until_reply(port, path, size_mib, *, chunked, cookie="", sample_rss=lambda: None):
    """Send on one loopback connection while checking for an early response."""
    block = f"{MIB:x}\r\n".encode() + BLOCK + b"\r\n" if chunked else BLOCK
    with socket.create_connection(("127.0.0.1", port), timeout=7) as sock:
        send_headers(sock, port, path, length=None if chunked else size_mib * MIB, cookie=cookie)
        sock.setblocking(False)
        wire_bytes = 0
        next_sample = 0.0
        pending = memoryview(block)
        chunks_left = size_mib
        deadline = monotonic() + 10
        while chunks_left:
            now = monotonic()
            assert now < deadline, f"No reply after sending {wire_bytes} bytes"
            if now >= next_sample:
                sample_rss()
                next_sample = now + 0.05
            readable, writable, _ = select([sock], [sock], [], min(0.1, deadline - now))
            if readable:
                break
            if writable:
                try:
                    sent = sock.send(pending)
                except BlockingIOError:
                    continue
                except (BrokenPipeError, ConnectionResetError):
                    break
                wire_bytes += sent
                pending = pending[sent:]
                if not pending:
                    chunks_left -= 1
                    pending = memoryview(block)
        sock.settimeout(7)
        if not chunks_left and chunked:
            try:
                sock.sendall(b"0\r\n\r\n")
            except (BrokenPipeError, ConnectionResetError):
                pass
        try:
            reply = read_response(sock)
        except (RemoteDisconnected, ConnectionResetError):
            reply = None
        sample_rss()
        return reply, wire_bytes


@pytest.mark.parametrize("chunked", [False, True], ids=["content-length", "chunked"])
def test_large_anonymous_login_is_stopped_without_rss_growth(tmp_path, chunked):
    with running_app(tmp_path) as (browser, port, pid):
        baseline = rss_kib(pid)
        samples = [baseline]
        reply, sent = upload_until_reply(
            port, LOGIN_PATH, 200, chunked=chunked, sample_rss=lambda: samples.append(rss_kib(pid)),
        )
        if reply is None:
            assert sent < 20 * MIB, f"Connection closed without a response after sending {sent} bytes"
        else:
            assert_reply(reply, 413, "request_too_large")
            assert sent < 200 * MIB, f"Response arrived after sending {sent} bytes"
        response = browser.get("/health")
        assert response.status_code == 200, response.text
        samples.append(rss_kib(pid))
        growth = max(samples) - baseline
        assert growth < 40 * 1024, f"Peak server RSS increased by {growth / 1024:.1f} MiB"


def test_chunked_anonymous_login_gets_413_before_upload_finishes(tmp_path):
    chunk_header = f"{MIB:x}\r\n".encode("ascii")
    chunk = memoryview(chunk_header + BLOCK + b"\r\n")
    max_chunks = 8
    wire_bytes = 0
    raw_reply = bytearray()
    send_error = None
    body = None

    with running_app(tmp_path) as (_, port, _):
        with socket.create_connection(("127.0.0.1", port), timeout=7) as sock:
            send_headers(sock, port, LOGIN_PATH)
            sock.setblocking(False)
            deadline = monotonic() + 10
            while monotonic() < deadline:
                try:
                    data = sock.recv(4096)
                except BlockingIOError:
                    pass
                except ConnectionResetError:
                    break
                else:
                    if not data:
                        break
                    raw_reply.extend(data)
                    _, separator, payload = raw_reply.partition(b"\r\n\r\n")
                    if separator:
                        try:
                            body = json.loads(payload)
                        except (json.JSONDecodeError, UnicodeDecodeError):
                            pass
                        else:
                            break

                chunks_sent, offset = divmod(wire_bytes, len(chunk))
                if chunks_sent == max_chunks:
                    break
                readable, writable, _ = select([sock], [sock] if send_error is None else [], [], 0.1)
                if writable and not readable:
                    try:
                        wire_bytes += sock.send(chunk[offset:])
                    except BlockingIOError:
                        pass
                    except OSError as error:
                        send_error = type(error).__name__

    chunks_sent, offset = divmod(wire_bytes, len(chunk))
    sent = chunks_sent * MIB + min(MIB, max(0, offset - len(chunk_header)))
    observed = f"sent={sent} body bytes, reply={bytes(raw_reply[:200])!r}, send_error={send_error}"
    assert raw_reply.partition(b"\r\n")[0].split()[:2] == [b"HTTP/1.1", b"413"], observed
    assert isinstance(body, dict) and body.get("code") == "request_too_large", observed
    assert sent < max_chunks * MIB, observed


@pytest.mark.parametrize("path,code", [
    (LOGIN_PATH, "upload_stalled"),
    (RELAY_PATH, "upload_stalled"),
    ("/api/llm/ask", "timeout"),
], ids=["anonymous-login", "connected-relay", "authenticated-llm"])
def test_incomplete_http_body_gets_408_and_connection_close(tmp_path, path, code):
    with running_app(tmp_path) as (browser, port, _):
        if path != LOGIN_PATH:
            sign_in(browser)
        if path == RELAY_PATH:
            connect_profile(browser)

        with socket.create_connection(("127.0.0.1", port), timeout=7) as sock:
            started = monotonic()
            send_headers(sock, port, path, length=1000, cookie=cookie_header(browser))
            sock.sendall(b"x" * 10)
            reply = read_response(sock)
            elapsed = monotonic() - started

        headers = assert_reply(reply, 408, code)
        assert headers.get("connection", "").lower() == "close"
        assert IDLE_SECONDS <= elapsed <= 5.0, f"408 arrived after {elapsed:.3f} s"


@pytest.mark.parametrize("mode", ["connected-chunked", "connected-length", "anonymous-length"])
def test_proxy_upload_over_one_mib_gets_coded_413(tmp_path, mode):
    with running_app(tmp_path) as (browser, port, _):
        if mode != "anonymous-length":
            sign_in(browser)
            connect_profile(browser)
        cookie = cookie_header(browser)
        if mode == "connected-chunked":
            reply, _ = upload_until_reply(port, RELAY_PATH, 2, chunked=True, cookie=cookie)
        else:
            with socket.create_connection(("127.0.0.1", port), timeout=7) as sock:
                send_headers(sock, port, RELAY_PATH, length=2 * MIB, cookie=cookie)
                reply = read_response(sock)

        headers = assert_reply(reply, 413, "upload_too_large", {"limit_mib": 1})
        assert "connection" not in headers


def test_normal_account_and_llm_choice_requests_succeed(tmp_path):
    with running_app(tmp_path) as (browser, _, _):
        sign_in(browser)
        response = browser.get("/api/auth/me")
        assert response.status_code == 200, response.text
        assert response.json()["username"] == CREDENTIALS["username"]
        choice = browser.build_request("PUT", "/api/llm/choice", json={"id": "ollama"})
        assert len(choice.content) <= OTHER_BODY_LIMIT
        response = browser.send(choice)
        assert response.status_code == 200, response.text
        assert response.json() == {"selected": "ollama"}


REQUEST_SIZES = [
    ("POST", "/api/auth/register", {"username": 50, "password": 100}),
    ("POST", LOGIN_PATH, {"username": 255, "password": 100}),
    ("POST", "/api/auth/password", {"password": 100}),
    ("PATCH", "/api/auth/me", {"username": 50, "current_password": 100, "password": 100}),
    ("DELETE", "/api/auth/me", {"password": 100}),
    ("POST", "/api/admin/users", {"username": 50}),
    ("POST", "/api/profiles", {"name": 100, "server_url": 500, "api_key": 256}),
    ("PUT", "/api/llm/choice", {"id": 64}),
    ("PUT", "/api/llm/model", {"mouth_id": 64, "model": 200}),
    ("POST", "/api/llm/login/start", {"mouth_id": 64}),
    ("POST", "/api/llm/login/finish", {"handle": 64, "code": 16}),
    ("POST", "/api/llm/login/cancel", {"handle": 64, "code": 16}),
]


def test_maximum_json_field_lengths_fit_well_within_other_body_limit(tmp_path):
    rows = []
    with running_app(tmp_path) as (browser, _, _):
        sign_in(browser)
        for method, path, lengths in REQUEST_SIZES:
            sizes = []
            statuses = []
            for character in ("a", "\U0001f600"):
                fields = {name: character * length for name, length in lengths.items()}
                if path == "/api/profiles":
                    # Use a valid URL with the full field length and an escaped path.
                    prefix = UPSTREAM + "/"
                    fields["server_url"] = prefix + character * (lengths["server_url"] - len(prefix))
                body = json.dumps(fields, ensure_ascii=True).encode("ascii")
                response = browser.request(method, path, content=body, headers={"Content-Type": "application/json"})
                sizes.append(len(body))
                statuses.append(response.status_code)
            rows.append((f"{method} {path}", *sizes, *statuses))

    print(f"{'Request':<29} {'ASCII bytes':>11} {'Escaped bytes':>13} {'HTTP statuses':>15}")
    for endpoint, ascii_size, escaped_size, ascii_status, escaped_status in rows:
        print(f"{endpoint:<29} {ascii_size:>11} {escaped_size:>13} {ascii_status:>7} {escaped_status:>7}")
    rejected = [row for row in rows if {row[3], row[4]} & {408, 413}]
    assert not rejected, rejected
    largest = max(rows, key=lambda row: max(row[1:3]))
    assert max(largest[1:3]) <= OTHER_BODY_LIMIT // 2, (
        f"Largest request: {largest[0]}, {max(largest[1:3])} bytes. "
        f"Half of the body limit is {OTHER_BODY_LIMIT // 2} bytes."
    )
