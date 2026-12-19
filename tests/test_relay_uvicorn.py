"""Exercise the relay through real HTTP connections on loopback."""

import asyncio
from contextlib import asynccontextmanager, suppress
import hashlib
import json
import signal
import socket
import struct
import subprocess
import sys
from time import monotonic
from urllib.parse import parse_qs, quote, urlsplit
import zlib

import httpx
import pytest

from request_limits import MIB
from test_request_limits import assert_error, isolated_app


BLOCK = b"x" * (64 * 1024)
REPEATS = 30
START_APP = """
import asyncio
import json
from pathlib import Path
import signal
import socket
import sys

import httpx
import uvicorn
import main
import relay
import request_limits

request_limits.RECEIVE_IDLE_SECONDS = 0.6
request_limits.SEND_IDLE_SECONDS = float(sys.argv[2])
relay.SLOT_WAIT_SECONDS = 1.5
read_timeout = float(sys.argv[3])
make_client = main._new_relay_client

def dynamic_client():
    client = make_client()
    client.timeout = httpx.Timeout(30.0, read=read_timeout)
    return client

main._new_relay_client = dynamic_client

async def run():
    shared = await main.elabftw_client._get_client()
    shared.timeout = httpx.Timeout(30.0, read=read_timeout)
    report = Path("counts.json")

    def write_counts():
        pending = report.with_suffix(".tmp")
        pending.write_text(json.dumps(relay.open_counts()))
        pending.replace(report)

    asyncio.get_running_loop().add_signal_handler(signal.SIGUSR1, write_counts)
    server = uvicorn.Server(uvicorn.Config(
        main.app, loop="asyncio", http="h11", log_level="warning",
    ))
    await server.serve(sockets=[socket.socket(fileno=int(sys.argv[1]))])

asyncio.run(run())
"""


async def wait_for(check, timeout=10):
    deadline = monotonic() + timeout
    while not check():
        assert monotonic() < deadline, "Timed out waiting for relay state"
        await asyncio.sleep(0.02)


async def body_info(reader, headers):
    digest = hashlib.sha256()
    received = 0

    async def consume(size):
        nonlocal received
        while size:
            data = await reader.readexactly(min(size, len(BLOCK)))
            received += len(data)
            size -= len(data)
            digest.update(data)

    length = headers.get("content-length")
    encoding = headers.get("transfer-encoding")
    if length is not None:
        await consume(int(length))
    elif encoding == "chunked":
        while True:
            size = int(await reader.readuntil(b"\r\n"), 16)
            await consume(size)
            assert await reader.readexactly(2) == b"\r\n"
            if size == 0:
                break
    return {"length": length, "encoding": encoding, "bytes": received, "sha256": digest.hexdigest()}


class FakeElab:
    def __init__(self):
        self.connections = set()
        self.accepted = 0
        self.errors = []
        self.uploads_started = 0
        self.aborted_uploads = 0
        self.records = []
        self.held = 0
        self.release = asyncio.Event()
        self.image = None
        self.batch_seen = 0
        self.batch_ready = asyncio.Event()

    async def wait_for_batch(self, query):
        if "batch" in query:
            self.batch_seen += 1
            if self.batch_seen == int(query["batch"][0]):
                self.batch_ready.set()
            await self.batch_ready.wait()

    async def handle(self, reader, writer):
        self.connections.add(writer)
        self.accepted += 1
        try:
            while line := await reader.readline():
                method, url, _ = line.decode().split()
                path = urlsplit(url).path
                query = parse_qs(urlsplit(url).query)
                headers = {}
                while (line := await reader.readuntil(b"\r\n")) != b"\r\n":
                    key, value = line.decode().split(":", 1)
                    headers[key.lower()] = value.strip()

                if method in ("POST", "PATCH"):
                    self.uploads_started += 1
                    try:
                        record = await body_info(reader, headers)
                    except (asyncio.IncompleteReadError, ConnectionError):
                        self.aborted_uploads += 1
                        return
                    self.records.append(record)
                    data = json.dumps(record).encode()
                    writer.write(b"HTTP/1.1 201 Created\r\nContent-Type: application/json\r\n"
                                 b"Content-Length: %d\r\n\r\n" % len(data) + data)
                elif path.endswith("/cut"):
                    writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 8192\r\n\r\n" + b"x" * 512)
                    await writer.drain()
                    return
                elif path.endswith("/stall"):
                    writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 8192\r\n\r\n" + b"x" * 512)
                    await writer.drain()
                    await reader.read()
                    return
                elif path.endswith("/hold"):
                    self.held += 1
                    try:
                        writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\na")
                        await writer.drain()
                        await self.release.wait()
                        writer.write(b"b")
                    finally:
                        self.held -= 1
                elif path.endswith("/bytes"):
                    size = int(query["size"][0])
                    chunked = "chunked" in query
                    framing = b"Transfer-Encoding: chunked" if chunked else b"Content-Length: %d" % size
                    writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: image/png\r\n" + framing + b"\r\n\r\n")
                    await self.wait_for_batch(query)
                    for offset in range(0, size, len(BLOCK)):
                        block = BLOCK[:min(size - offset, len(BLOCK))]
                        writer.write(b"%x\r\n" % len(block) + block + b"\r\n" if chunked else block)
                        await writer.drain()
                        await asyncio.sleep(0)
                    if chunked:
                        writer.write(b"0\r\n\r\n")
                elif path.endswith("/photo"):
                    writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: image/png\r\n"
                                 b"Content-Length: %d\r\n\r\n" % len(self.image))
                    await self.wait_for_batch(query)
                    for offset in range(0, len(self.image), len(BLOCK)):
                        writer.write(self.image[offset:offset + len(BLOCK)])
                        await writer.drain()
                        await asyncio.sleep(0)
                elif path == "/":
                    writer.write(b"HTTP/1.1 200 OK\r\nConnection: close\r\nContent-Length: 2\r\n\r\nok")
                    await writer.drain()
                    return
                else:
                    writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok")
                await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        except Exception as exc:
            self.errors.append(exc)
        finally:
            writer.close()
            with suppress(ConnectionError):
                await writer.wait_closed()
            self.connections.discard(writer)


class RelayServer:
    def __init__(self, port, process, app_dir, fake, upstream, log):
        self.port = port
        self.process = process
        self.app_dir = app_dir
        self.fake = fake
        self.upstream = upstream
        self.log = log

    def path(self, route, tail):
        prefix = f"/api/proxy/{quote(self.upstream, safe='')}" if route == "dynamic" else "/api/elabftw"
        return f"{prefix}/api/v2/{tail}"

    def browser(self):
        return httpx.AsyncClient(
            base_url=f"http://127.0.0.1:{self.port}", timeout=20, trust_env=False,
            limits=httpx.Limits(max_connections=40, max_keepalive_connections=40),
        )

    async def sign_in(self, browser, username="relay-user"):
        data = {"username": username, "password": "test-password-12345"}
        for action in ("register", "login"):
            result = await browser.post(f"/api/auth/{action}", json=data)
            assert result.status_code == 200, result.text
        result = await browser.post("/api/profiles", json={
            "name": "Loopback", "server_url": self.upstream, "api_key": "test-key",
        })
        assert result.status_code == 200, result.text
        result = await browser.post(f"/api/profiles/{result.json()['id']}/connect")
        assert result.status_code == 200, result.text

    async def counts(self):
        report = self.app_dir / "counts.json"
        report.unlink(missing_ok=True)
        self.process.send_signal(signal.SIGUSR1)
        await wait_for(report.exists)
        return json.loads(report.read_text())

    async def wait_for_counts(self, **expected):
        deadline = monotonic() + 10
        while True:
            counts = await self.counts()
            if all(counts[key] == value for key, value in expected.items()):
                return
            assert monotonic() < deadline, (counts, expected, self.log.read_text()[-5000:])

    async def assert_idle(self, *, sockets=True):
        await self.wait_for_counts(users=0, slots=0, waiters=0, upstream_open=0, clients_open=0)
        if sockets:
            await wait_for(lambda: not self.fake.connections)

    @asynccontextmanager
    async def raw(self, browser, method, path, *, headers="", small_receive_buffer=False):
        with socket.socket() as sock:
            if small_receive_buffer:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
            sock.setblocking(False)
            loop = asyncio.get_running_loop()
            await loop.sock_connect(sock, ("127.0.0.1", self.port))
            cookies = "; ".join(f"{name}={value}" for name, value in browser.cookies.items())
            head = (f"{method} {path} HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n"
                    f"Cookie: {cookies}\r\n{headers}\r\n")
            await loop.sock_sendall(sock, head.encode())
            yield sock, loop


@asynccontextmanager
async def running_relay(tmp_path, *, limit=100, send_idle=2, upstream_idle=10):
    app_dir, env = isolated_app(tmp_path)
    fake = FakeElab()
    upstream_server = await asyncio.start_server(fake.handle, "127.0.0.1", 0)
    upstream = f"http://127.0.0.1:{upstream_server.sockets[0].getsockname()[1]}"
    env.update(
        ELABFTW_URL=upstream, PROXY_ALLOWED_HOSTS=upstream, PROXY_MAX_BODY_MIB=str(limit),
        SESSION_COOKIE_SECURE="false", ADMIN_VALIDATE="false",
        HOME=str(tmp_path), PYTHONDONTWRITEBYTECODE="1",
    )
    log = tmp_path / "uvicorn.log"
    async with upstream_server:
        with socket.socket() as listener, log.open("w") as output:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
            listener.listen()
            process = subprocess.Popen(
                [sys.executable, "-c", START_APP, str(listener.fileno()), str(send_idle), str(upstream_idle)],
                pass_fds=(listener.fileno(),), cwd=app_dir, env=env, stdout=output, stderr=subprocess.STDOUT,
            )
        relay_server = RelayServer(port, process, app_dir, fake, upstream, log)
        try:
            async with relay_server.browser() as browser:
                deadline = monotonic() + 15
                while True:
                    assert process.poll() is None and monotonic() < deadline, log.read_text()
                    try:
                        if (await browser.get("/health", timeout=0.3)).status_code == 200:
                            break
                    except httpx.TransportError:
                        pass
                    await asyncio.sleep(0.05)
                yield relay_server, browser
        finally:
            fake.release.set()
            fake.batch_ready.set()
            process.terminate()
            try:
                await wait_for(lambda: process.poll() is not None)
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait(timeout=5)
            assert not fake.errors


async def raw_reply(sock, loop):
    data = b""
    async with asyncio.timeout(5):
        while b"\r\n\r\n" not in data:
            part = await loop.sock_recv(sock, 65536)
            assert part, data
            data += part
        head, body = data.split(b"\r\n\r\n", 1)
        status = int(head.split()[1])
        length = next(int(line.split(b":")[1]) for line in head.lower().split(b"\r\n")
                      if line.startswith(b"content-length:"))
        while len(body) < length:
            part = await loop.sock_recv(sock, 65536)
            assert part, body
            body += part
        return status, json.loads(body)


@pytest.mark.parametrize("route", ["dynamic", "fixed"])
def test_wire_framing_and_incomplete_uploads(tmp_path, route):
    async def scenario():
        async with running_relay(tmp_path, limit=1) as (server, browser):
            await server.sign_in(browser)
            path = server.path(route, "upload")

            async def chunks():
                yield b"abc"
                yield b"def"

            result = await browser.post(path, content=b"abcdef")
            assert result.status_code == 201
            assert result.json() == {
                "length": "6", "encoding": None, "bytes": 6,
                "sha256": hashlib.sha256(b"abcdef").hexdigest(),
            }
            result = await browser.patch(path, content=chunks())
            assert result.status_code == 201
            assert result.json() == {
                "length": None, "encoding": "chunked", "bytes": 6,
                "sha256": hashlib.sha256(b"abcdef").hexdigest(),
            }
            async with server.raw(browser, "POST", path) as (sock, loop):
                status, payload = await raw_reply(sock, loop)
            assert status == 201
            assert payload["length"] == "0" and payload["encoding"] is None and payload["bytes"] == 0

            chunk = b"%x\r\n" % len(BLOCK) + BLOCK + b"\r\n"
            async with server.raw(
                browser, "POST", path, headers="Transfer-Encoding: chunked\r\n",
            ) as (sock, loop):
                for _ in range(MIB // len(BLOCK)):
                    await loop.sock_sendall(sock, chunk)
                await loop.sock_sendall(sock, b"1\r\nx\r\n")
                status, payload = await raw_reply(sock, loop)
            assert status == 413
            assert_error(payload, "upload_too_large", {"limit_mib": 1})

            async with server.raw(
                browser, "PATCH", path, headers="Content-Length: 4096\r\n",
            ) as (sock, loop):
                await loop.sock_sendall(sock, b"part")
                status, payload = await raw_reply(sock, loop)
            assert status == 408
            assert_error(payload, "upload_stalled")
            await wait_for(lambda: server.fake.aborted_uploads == 2)
            assert len(server.fake.records) == 3
            await server.assert_idle(sockets=False)

    asyncio.run(scenario())


@pytest.mark.parametrize("route", ["dynamic", "fixed"])
@pytest.mark.parametrize("tail", ["bytes?size=2097152&chunked=1", "cut"], ids=["over-limit", "short-reply"])
def test_incomplete_reply_is_a_transfer_failure(tmp_path, route, tail):
    async def scenario():
        async with running_relay(tmp_path, limit=1) as (server, browser):
            await server.sign_in(browser)
            async with browser.stream("GET", server.path(route, tail)) as response:
                assert response.status_code == 200
                received = 0
                with pytest.raises(httpx.RemoteProtocolError):
                    async for chunk in response.aiter_raw():
                        received += len(chunk)
                assert 0 < received <= MIB
            await server.assert_idle(sockets=False)

    asyncio.run(scenario())


def test_gate_is_per_user_and_disconnect_clears_waiter(tmp_path):
    async def scenario():
        async with running_relay(tmp_path) as (server, browser), server.browser() as other:
            await server.sign_in(browser)
            await server.sign_in(other, "other-user")
            hold = server.path("fixed", "hold")
            responses = []
            try:
                responses = await asyncio.gather(*(
                    browser.send(browser.build_request("GET", hold), stream=True) for _ in range(32)
                ))
                assert all(response.status_code == 200 for response in responses)
                await server.wait_for_counts(slots=32, upstream_open=32)
                item = server.path("dynamic", "item")
                async with server.raw(browser, "GET", item):
                    await server.wait_for_counts(waiters=1)
                await server.wait_for_counts(waiters=0, slots=32)

                start = monotonic()
                busy = asyncio.create_task(browser.get(item))
                try:
                    await server.wait_for_counts(waiters=1)
                    result = await other.get(item)
                    assert result.status_code == 200
                    assert not busy.done()
                    result = await busy
                    assert monotonic() - start >= 1.4
                    assert result.status_code == 503
                    assert result.headers["Retry-After"] == "5"
                    assert_error(result.json(), "relay_busy")
                finally:
                    busy.cancel()
                    await asyncio.gather(busy, return_exceptions=True)

                next_in_line = asyncio.create_task(browser.get(item))
                await server.wait_for_counts(waiters=1)
                server.fake.release.set()
                assert await asyncio.gather(*(response.aread() for response in responses)) == [b"ab"] * 32
                assert (await next_in_line).status_code == 200
            finally:
                server.fake.release.set()
                await asyncio.gather(*(response.aclose() for response in responses))
            await server.assert_idle(sockets=False)

    asyncio.run(scenario())


@pytest.mark.parametrize("scene", ["browser-drop", "browser-stops-reading", "upstream-stall",
                                  "upstream-cut", "upload-drop"])
def test_repeated_abuse_releases_connections(tmp_path, scene):
    async def scenario():
        upstream_idle = 0.8 if scene == "upstream-stall" else 20
        async with running_relay(tmp_path, send_idle=0.2, upstream_idle=upstream_idle) as (server, browser):
            await server.sign_in(browser)

            async def abuse(index):
                route = "dynamic" if index % 2 else "fixed"
                if scene == "upload-drop":
                    length = "Content-Length: 4096" if index % 2 else "Transfer-Encoding: chunked"
                    async with server.raw(
                        browser, "POST", server.path(route, "upload"), headers=f"{length}\r\n",
                    ) as (sock, loop):
                        await loop.sock_sendall(sock, b"part" if index % 2 else b"4\r\npart\r\n")
                        await wait_for(lambda: server.fake.uploads_started >= index + 1)
                elif scene == "browser-stops-reading":
                    async with server.raw(
                        browser, "GET", server.path(route, f"bytes?size={100 * MIB}"),
                        small_receive_buffer=True,
                    ) as (sock, loop):
                        part = await asyncio.wait_for(loop.sock_recv(sock, 4096), timeout=5)
                        assert part.startswith(b"HTTP/1.1 200")
                        await wait_for(lambda: not server.fake.connections)
                else:
                    tail = "cut" if scene == "upstream-cut" else "stall"
                    async with browser.stream("GET", server.path(route, tail)) as response:
                        assert response.status_code == 200
                        chunks = response.aiter_raw()
                        assert await anext(chunks) == b"x" * 512
                        if scene != "browser-drop":
                            with pytest.raises(httpx.RemoteProtocolError):
                                await anext(chunks)

            if scene in {"upload-drop", "browser-stops-reading"}:
                for index in range(REPEATS):
                    await abuse(index)
            else:
                await asyncio.gather(*(abuse(index) for index in range(REPEATS)))
            await server.assert_idle()
            if scene == "browser-stops-reading":
                assert "name=send_stalled" in server.log.read_text()
            if scene == "upload-drop":
                assert server.fake.aborted_uploads == REPEATS
                assert not server.fake.records

    asyncio.run(scenario())


def make_png():
    width = height = 1024
    scanline = b"\0" + b"\x12\x36\x91" * width

    def chunk(kind, data):
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data)))

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
            + chunk(b"IDAT", zlib.compress(scanline * height, level=0)) + chunk(b"IEND", b""))


def test_large_image_upload_and_32_parallel_fixed_downloads(tmp_path):
    async def scenario():
        async with running_relay(tmp_path) as (server, browser):
            await server.sign_in(browser)
            image = server.fake.image = make_png()
            digest = hashlib.sha256(image).hexdigest()
            assert len(image) > 3 * MIB
            result = await browser.post(
                server.path("fixed", "upload"), content=image, headers={"Content-Type": "image/png"},
            )
            assert result.status_code == 201
            assert result.json()["bytes"] == len(image)
            assert result.json()["sha256"] == digest

            async def download(batch=""):
                path = server.path("fixed", "photo" + batch)
                async with browser.stream("GET", path) as response:
                    assert response.status_code == 200
                    assert response.headers["Content-Type"] == "image/png"
                    assert response.headers["Content-Length"] == str(len(image))
                    actual = hashlib.sha256()
                    async for chunk in response.aiter_raw():
                        actual.update(chunk)
                    assert actual.hexdigest() == digest

            await asyncio.gather(*(download("?batch=32") for _ in range(32)))
            assert server.fake.batch_seen == 32
            opened = server.fake.accepted
            await download()
            assert server.fake.accepted == opened
            await server.assert_idle(sockets=False)

    asyncio.run(scenario())


async def rss_kib(pid):
    try:
        # Linux (the slim image has no ps); on macOS there is no /proc.
        with open(f"/proc/{pid}/status", encoding="utf-8", errors="replace") as status:
            for line in status:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1])
        raise ValueError(f"Missing VmRSS in /proc/{pid}/status")
    except FileNotFoundError:
        pass
    process = await asyncio.create_subprocess_exec(
        "ps", "-o", "rss=", "-p", str(pid), stdout=subprocess.PIPE,
    )
    output, _ = await process.communicate()
    assert process.returncode == 0
    return int(output.strip())


@pytest.mark.parametrize("route", ["dynamic", "fixed"])
def test_eight_100_mib_replies_do_not_accumulate_in_relay_memory(tmp_path, route):
    async def scenario():
        async with running_relay(tmp_path) as (server, browser):
            await server.sign_in(browser)
            result = await browser.get(server.path(route, "item"))
            assert result.status_code == 200
            baseline = await rss_kib(server.process.pid)
            samples = []
            finished = asyncio.Event()
            size = 100 * MIB

            async def sample():
                while not finished.is_set():
                    samples.append(await rss_kib(server.process.pid))
                    await asyncio.sleep(0.025)

            async def download():
                path = server.path(route, f"bytes?size={size}&batch=8")
                async with browser.stream("GET", path) as response:
                    assert response.status_code == 200
                    assert response.headers["Content-Length"] == str(size)
                    received = 0
                    async for chunk in response.aiter_raw():
                        received += len(chunk)
                    assert received == size

            monitor = asyncio.create_task(sample())
            try:
                await asyncio.gather(*(download() for _ in range(8)))
            finally:
                finished.set()
                await monitor
            assert server.fake.batch_seen == 8
            assert len(samples) >= 2
            growth = max(samples) - baseline
            print(f"{route}: peak RSS grew {growth / 1024:.1f} MiB")
            assert growth < 100 * 1024, (route, baseline, max(samples))
            await server.assert_idle(sockets=route == "dynamic")

    asyncio.run(scenario())
