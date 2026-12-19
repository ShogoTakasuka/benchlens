"""Exercise slot handling over real HTTP with loopback-only peers."""

import asyncio
from contextlib import asynccontextmanager, suppress
from pathlib import Path
import json
import signal
import socket
import subprocess
import sys
from time import monotonic
from urllib.parse import quote, urlsplit

import httpx

from test_relay_uvicorn import RelayServer, raw_reply, wait_for
from test_request_limits import assert_error, isolated_app


ASK = "/api/llm/ask"
STATUS = "/api/llm/status"
LOGIN = "/api/llm/login"
PASSWORD = "slot-fixture-password"
EMPTY = {"held": 0, "waiting": 0, "users": 0}
PHOTO = b"\x89PNG\r\n\x1a\n" + b"x" * 16

FAKE_CLI = """
import sys
import time

if sys.argv[1:3] == ["auth", "login"]:
    print("https://claude.example.test/oauth/fixture", flush=True)
    time.sleep(30)
elif sys.argv[1:3] == ["auth", "status"]:
    sys.exit(1)
"""

START_APP = """
import asyncio
import json
from pathlib import Path
import signal
import socket
import sys
import time

import uvicorn
from sqlalchemy import select

import auth_router
import llm_registry
import main
from models import User
import proxy_policy
import relay
import request_limits

request_limits.LLM_BODY_SECONDS = 2.0
getaddrinfo = socket.getaddrinfo
is_public_address = proxy_policy.is_public_address

def resolve(host, port, *args, **kwargs):
    delay = {"photos.test": 0.3, "slow-profile.test": 3.0, "fast.test": 0.0}.get(host)
    if delay is None and host.startswith("slow-"):
        delay = 3.0
    if delay is not None:
        time.sleep(delay)
        host = "127.0.0.1"
    return getaddrinfo(host, port, *args, **kwargs)

socket.getaddrinfo = resolve
proxy_policy.is_public_address = lambda address: (
    address == "127.0.0.1" or is_public_address(address)
)

def write_counts():
    report = Path("counts.json")
    pending = report.with_suffix(".tmp")
    pending.write_text(json.dumps({
        "resolve": proxy_policy.resolve_gate_counts(),
        "relay": relay.open_counts(),
        **llm_registry.gate_counts(),
    }))
    pending.replace(report)

async def hold_test_slots():
    # Reserve the real gates in-process. Only the overflow request crosses HTTP.
    async with auth_router.db_manager.get_session() as db:
        user = await db.scalar(select(User.public_id).where(User.username == "slot-holder"))
    assert user is not None
    held = []
    waiters = []
    try:
        for _ in range(4):
            held.append(await llm_registry.take_ask_slot(user))
        for _ in range(2):
            held.append(await llm_registry._status_gate.acquire(user))
        for _ in range(32):
            waiters.append(asyncio.create_task(llm_registry._status_gate.acquire(user)))
        await asyncio.Future()
    finally:
        for waiter in waiters:
            waiter.cancel()
        for result in await asyncio.gather(*waiters, return_exceptions=True):
            if isinstance(result, request_limits.SlotToken):
                result.release()
        for token in held:
            token.release()

async def run():
    loop = asyncio.get_running_loop()
    loop.add_signal_handler(signal.SIGUSR1, write_counts)
    reservations = None

    def toggle_test_slots():
        nonlocal reservations
        if reservations is None:
            reservations = asyncio.create_task(hold_test_slots())
        else:
            reservations.cancel()

    if sys.argv[2] == "reserve":
        loop.add_signal_handler(signal.SIGUSR2, toggle_test_slots)
    server = uvicorn.Server(uvicorn.Config(
        main.app, loop="asyncio", http="h11", log_level="warning",
        timeout_graceful_shutdown=3,
    ))
    try:
        await server.serve(sockets=[socket.socket(fileno=int(sys.argv[1]))])
    finally:
        if reservations is not None:
            reservations.cancel()
            await asyncio.gather(reservations, return_exceptions=True)

asyncio.run(run())
"""


class LocalPeer:
    def __init__(self):
        self.photos_seen = 0
        self.tags_delay = 0.0
        self.chat_delay = 0.0
        self.open = {"tags": 0, "chat": 0}
        self.peak = {"tags": 0, "chat": 0}
        self.photos_ready = asyncio.Event()
        self.chat_started = asyncio.Event()
        self.chat_release = asyncio.Event()
        self.pause_chat = False
        self.chat_status = 200
        self.errors = []

    async def delayed(self, name, seconds):
        self.open[name] += 1
        self.peak[name] = max(self.peak[name], self.open[name])
        try:
            await asyncio.sleep(seconds)
        finally:
            self.open[name] -= 1

    async def handle(self, reader, writer):
        try:
            head = await reader.readuntil(b"\r\n\r\n")
            line, *headers = head.rstrip().split(b"\r\n")
            path = urlsplit(line.split()[1].decode()).path
            length = next((int(h.split(b":", 1)[1]) for h in headers
                           if h.lower().startswith(b"content-length:")), 0)
            await reader.readexactly(length)
            status, mime = 200, "application/json"
            if path == "/api/v2/photo":
                self.photos_seen += 1
                if self.photos_seen == 32:
                    self.photos_ready.set()
                await self.photos_ready.wait()
                data, mime = PHOTO, "image/png"
            elif path == "/api/tags":
                data = b'{"models":[{"name":"fixture-model"}]}'
                await self.delayed("tags", self.tags_delay)
            elif path == "/api/chat":
                self.chat_started.set()
                await self.delayed("chat", self.chat_delay)
                if self.pause_chat:
                    await self.chat_release.wait()
                status = self.chat_status
                if status == 500:
                    data = b'{"error":"fixture failure"}'
                else:
                    data = b'{"message":{"content":"fixture answer"},"done":true}\n'
            else:
                data = b'{"ok":true}'
            reason = "OK" if status == 200 else "Internal Server Error"
            writer.write((f"HTTP/1.1 {status} {reason}\r\nContent-Type: {mime}\r\n"
                          f"Content-Length: {len(data)}\r\nConnection: close\r\n\r\n").encode() + data)
            await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        except Exception as exc:
            self.errors.append(exc)
        finally:
            writer.close()
            with suppress(ConnectionError):
                await writer.wait_closed()


def configure_peer(tmp_path, env, origin, cli_count):
    homes = tmp_path / "llm-homes"
    mouths = [{"id": "ollama", "kind": "ollama", "label": "Fixture Ollama",
               "base_url": origin, "model": "fixture-model", "images": True}]
    if cli_count:
        executable = tmp_path / "fake-claude"
        executable.write_text(f"#!{sys.executable}\n{FAKE_CLI}", encoding="utf-8")
        executable.chmod(0o700)
        for index in range(cli_count):
            mouths.append({"id": f"cli-{index}", "kind": "claude", "label": f"Fixture CLI {index}",
                           "executable": str(executable)})
    config = tmp_path / "llm.json"
    config.write_text(json.dumps({
        "version": 1, "login_root": str(homes), "mouths": mouths, "default": "ollama",
    }), encoding="utf-8")
    env.update(LLM_CONFIG=str(config), LLM_LOGIN_ROOT=str(homes))


@asynccontextmanager
async def running_app(tmp_path, *, reservations=False, cli_count=0):
    app_dir, env = isolated_app(tmp_path)
    peer = LocalPeer()
    async with await asyncio.start_server(peer.handle, "127.0.0.1", 0) as upstream:
        peer_port = upstream.sockets[0].getsockname()[1]
        origin = f"http://127.0.0.1:{peer_port}"
        env.update(
            HOME=str(tmp_path), TMPDIR=str(tmp_path), PYTHONDONTWRITEBYTECODE="1",
            SESSION_COOKIE_SECURE="false", ADMIN_VALIDATE="false",
        )
        configure_peer(tmp_path, env, origin, cli_count)
        log = tmp_path / "uvicorn.log"
        with socket.socket() as listener, log.open("w") as output:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
            listener.listen()
            fd = listener.fileno()
            process = subprocess.Popen(
                [sys.executable, "-c", START_APP, str(fd), "reserve" if reservations else "normal"],
                pass_fds=(fd,), cwd=app_dir, env=env, stdout=output, stderr=subprocess.STDOUT,
            )
        server = RelayServer(port, process, app_dir, peer, origin, log)
        try:
            async with server.browser() as browser:
                deadline = monotonic() + 12
                while True:
                    assert process.poll() is None and monotonic() < deadline, log.read_text()
                    try:
                        if (await browser.get("/health", timeout=0.3)).status_code == 200:
                            break
                    except httpx.TransportError:
                        pass
                    await asyncio.sleep(0.05)
                yield server, browser, peer_port
        finally:
            peer.photos_ready.set()
            peer.chat_release.set()
            if process.poll() is None:
                process.terminate()
            try:
                await wait_for(lambda: process.poll() is not None, timeout=5)
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait(timeout=3)
            assert not peer.errors, peer.errors


async def sign_in(browser, username):
    payload = {"username": username, "password": PASSWORD}
    for action in ("register", "login"):
        reply = await browser.post(f"/api/auth/{action}", json=payload)
        assert reply.status_code == 200, reply.text
    return reply.json()


async def create_profile(browser, origin):
    return await browser.post("/api/profiles", json={
        "name": "Fixture eLabFTW", "server_url": origin, "api_key": "fixture-key",
    })


async def expect_ask(browser):
    reply = await browser.post(ASK, json={"question": "Fixture question"})
    assert reply.status_code == 200, reply.text
    assert reply.json()["answer"] == "fixture answer"


async def expect_status(browser):
    reply = await browser.get(STATUS)
    assert reply.status_code == 200, reply.text
    assert reply.json()["enabled"] is True, reply.text


def test_slow_lookup_allows_other_users_requests(tmp_path):
    async def scenario():
        async with running_app(tmp_path) as (server, browser, peer_port), server.browser() as other:
            await sign_in(browser, "slow-profile-owner")
            await server.sign_in(other, "ordinary-user")
            async with asyncio.TaskGroup() as tasks:
                profile = tasks.create_task(create_profile(browser, f"http://slow-profile.test:{peer_port}"))
                await server.wait_for_counts(resolve={"held": 1, "waiting": 0, "users": 1})
                async with asyncio.timeout(2):
                    relay_response, _, _ = await asyncio.gather(
                        other.get(server.path("dynamic", "info")), expect_status(other), expect_ask(other),
                    )
                    assert relay_response.status_code == 200, relay_response.text
                assert not profile.done(), "The ordinary requests must overlap the slow lookup"
            assert profile.result().status_code == 200, profile.result().text
            await server.wait_for_counts(resolve=EMPTY)

    asyncio.run(asyncio.wait_for(scenario(), timeout=50))


def test_k3_32_photos_all_arrive_through_slow_dns(tmp_path):
    async def scenario():
        async with running_app(tmp_path) as (server, browser, peer_port):
            await sign_in(browser, "photo-reader")
            origin = f"http://photos.test:{peer_port}"
            profile = await create_profile(browser, origin)
            assert profile.status_code == 200, profile.text
            connected = await browser.post(f"/api/profiles/{profile.json()['id']}/connect")
            assert connected.status_code == 200, connected.text
            path = f"/api/proxy/{quote(origin, safe='')}/api/v2/photo"

            async def download():
                start = monotonic()
                try:
                    reply = await browser.get(path)
                except httpx.TransportError as exc:
                    return monotonic() - start, str(exc), False
                return monotonic() - start, reply.status_code, reply.content == PHOTO

            results = await asyncio.gather(*(download() for _ in range(32)))
            longest = max(seconds for seconds, _, _ in results)
            message = f"K3 longest photo download: {longest:.3f}s"
            print(message, flush=True)
            failures = [status for _, status, correct in results if status != 200 or not correct]
            assert not failures, f"{message}; failed downloads: {failures!r}"
            assert server.fake.photos_seen == 32, message
            await server.wait_for_counts(resolve=EMPTY, relay={
                "users": 0, "slots": 0, "waiters": 0, "upstream_open": 0, "clients_open": 0,
            })

    asyncio.run(asyncio.wait_for(scenario(), timeout=50))


def test_k5_capacity_errors_leave_other_users_ai_enabled(tmp_path):
    async def scenario():
        async with (
            running_app(tmp_path, reservations=True, cli_count=1) as (server, admin, _),
            server.browser() as holder,
            server.browser() as other,
            server.browser() as fresh_browser,
            server.browser() as spare_browser,
        ):
            await sign_in(admin, "fixture-admin")
            await sign_in(holder, "slot-holder")
            await sign_in(other, "ordinary-user")
            spare = await sign_in(spare_browser, "spare-user")
            server.process.send_signal(signal.SIGUSR2)
            try:
                await server.wait_for_counts(
                    ask={"held": 4, "waiting": 0, "users": 1},
                    status={"held": 2, "waiting": 32, "users": 1},
                )
                async with asyncio.timeout(3):
                    ask = await holder.post(ASK, json={"question": "Fixture question"})
                    status = await holder.get(STATUS)
                    for reply in (ask, status):
                        assert reply.status_code == 429, reply.text
                        assert_error(reply.json(), "commands_busy")
                    state, login, disabled, _, _ = await asyncio.gather(
                        other.get(f"{LOGIN}/state", params={"mouth_id": "cli-0"}),
                        fresh_browser.post("/api/auth/login", json={
                            "username": "ordinary-user", "password": PASSWORD,
                        }),
                        admin.post(f"/api/admin/users/{spare['id']}/disable"),
                        expect_status(other),
                        expect_ask(other),
                    )
                    for reply in (state, login, disabled):
                        assert reply.status_code == 200, reply.text
                    assert disabled.json()["status"] == "disabled", disabled.text
                    await expect_status(other)
            finally:
                server.process.send_signal(signal.SIGUSR2)
            await server.wait_for_counts(ask=EMPTY, status=EMPTY)

    asyncio.run(asyncio.wait_for(scenario(), timeout=50))


def test_one_account_login_limit_duplicate_and_cancel(tmp_path):
    async def scenario():
        async with running_app(tmp_path, cli_count=5) as (_, browser, _):
            await sign_in(browser, "login-user")
            handles = []

            async def start(index):
                return await browser.post(f"{LOGIN}/start", json={"mouth_id": f"cli-{index}"})

            async def start_and_track(index):
                reply = await start(index)
                assert reply.status_code == 200, reply.text
                handles.append(reply.json()["handle"])

            async def cancel(handle):
                reply = await browser.post(f"{LOGIN}/cancel", json={"handle": handle})
                assert reply.status_code == 200, reply.text
                handles.remove(handle)

            try:
                for index in range(4):
                    await start_and_track(index)
                busy = await start(4)
                assert busy.status_code == 429, busy.text
                assert_error(busy.json(), "login_busy")
                duplicate = await start(0)
                assert duplicate.status_code == 409, duplicate.text
                assert_error(duplicate.json(), "login_in_progress")
                await cancel(handles[0])
                await start_and_track(0)
            finally:
                for handle in handles.copy():
                    await cancel(handle)

    asyncio.run(asyncio.wait_for(scenario(), timeout=50))


def test_ask_slots_return_on_completion_or_disconnect(tmp_path):
    async def scenario():
        async with running_app(tmp_path) as (server, browser, _):
            await sign_in(browser, "ask-user")
            await expect_ask(browser)
            await server.wait_for_counts(ask=EMPTY)

            peer = server.fake
            peer.chat_status = 500
            failure = await browser.post(ASK, json={"question": "Fixture question"})
            assert failure.status_code == 502, failure.text
            assert_error(failure.json(), "http_500")
            await server.wait_for_counts(ask=EMPTY)
            peer.chat_status = 200

            held = {"held": 1, "waiting": 0, "users": 1}
            headers = "Content-Length: 100\r\nContent-Type: application/json\r\n"
            async with server.raw(browser, "POST", ASK, headers=headers) as (sock, loop):
                await loop.sock_sendall(sock, b"{")
                await server.wait_for_counts(ask=held)
            await server.wait_for_counts(ask=EMPTY)

            async with server.raw(browser, "POST", ASK, headers=headers) as (sock, loop):
                await loop.sock_sendall(sock, b"{")
                await server.wait_for_counts(ask=held)
                status, payload = await raw_reply(sock, loop)
                assert status == 408, payload
                assert_error(payload, "timeout")
            await server.wait_for_counts(ask=EMPTY)

            peer.pause_chat = True
            peer.chat_started.clear()
            body = b'{"question":"Fixture question"}'
            headers = f"Content-Length: {len(body)}\r\nContent-Type: application/json\r\n"
            async with server.raw(browser, "POST", ASK, headers=headers) as (sock, loop):
                await loop.sock_sendall(sock, body)
                await asyncio.wait_for(peer.chat_started.wait(), 5)
                await server.wait_for_counts(ask=held)
            try:
                await server.wait_for_counts(ask=held)
            finally:
                peer.chat_release.set()
            await server.wait_for_counts(ask=EMPTY)

    asyncio.run(asyncio.wait_for(scenario(), timeout=50))


# The three scenes below are the attack scenes of the verification list, kept small and bounded:
# one process, loopback peers, a few hundred short requests over reused connections.

def wide_browser(server):
    return httpx.AsyncClient(
        base_url=f"http://127.0.0.1:{server.port}", timeout=60, trust_env=False,
        limits=httpx.Limits(max_connections=120, max_keepalive_connections=120),
    )


async def timed(call, limit):
    start = monotonic()
    try:
        reply = await asyncio.wait_for(call(), limit)
    except (TimeoutError, httpx.HTTPError) as exc:
        return type(exc).__name__, monotonic() - start
    return reply, monotonic() - start


def assert_prompt(results, limit, scene):
    for name, (reply, seconds) in results.items():
        status = getattr(reply, "status_code", reply)
        assert status == 200 and seconds < limit, f"{scene}: {name} gave {status} after {seconds:.2f}s (limit {limit}s)"


async def connect_profile(browser, origin):
    created = await create_profile(browser, origin)
    assert created.status_code == 200, created.text
    connected = await browser.post(f"/api/profiles/{created.json()['id']}/connect")
    assert connected.status_code == 200, connected.text


def test_scene_4_fifty_slow_names_do_not_stall_other_users(tmp_path):
    async def scenario():
        async with running_app(tmp_path) as (server, browser, peer_port), wide_browser(server) as flooder, \
                server.browser() as other:
            await sign_in(browser, "first-account")
            await sign_in(flooder, "name-flooder")
            await sign_in(other, "ordinary-user")
            origin = f"http://fast.test:{peer_port}"
            await connect_profile(other, origin)
            relay_path = f"/api/proxy/{quote(origin, safe='')}/api/v2/info"
            started = monotonic()
            flood = [asyncio.create_task(create_profile(flooder, f"http://slow-{index}.test:{peer_port}"))
                     for index in range(50)]
            seen = []
            for moment in (1.0, 3.0, 5.0):
                await asyncio.sleep(max(0, started + moment - monotonic()))
                results = dict(zip(("relay", "status", "ask"), await asyncio.gather(
                    timed(lambda: other.get(relay_path), 2.0),
                    timed(lambda: other.get(STATUS), 2.0),
                    timed(lambda: other.post(ASK, json={"question": "Fixture question"}), 2.0),
                )))
                assert_prompt(results, 2.0, f"slow names at {moment}s")
                seen.append({name: round(seconds, 2) for name, (_, seconds) in results.items()})
            print("scene 4, other user's seconds while 50 slow names run:", seen, flush=True)
            await asyncio.gather(*flood, return_exceptions=True)
            await server.wait_for_counts(resolve=EMPTY)

    asyncio.run(asyncio.wait_for(scenario(), timeout=58))


def test_scene_8_sixty_questions_and_two_hundred_checks_do_not_stall_other_users(tmp_path):
    async def scenario():
        async with running_app(tmp_path, cli_count=1) as (server, browser, peer_port), wide_browser(server) as flooder, \
                server.browser() as other:
            await sign_in(browser, "first-account")
            await sign_in(flooder, "ai-flooder")
            await sign_in(other, "ordinary-user")
            await sign_in(server.browser(), "spare-account")
            listing = (await browser.get("/api/admin/users")).json()
            listing = listing if isinstance(listing, list) else listing["users"]
            spare = next(user["id"] for user in listing if user["username"] == "spare-account")
            peer = server.fake
            peer.tags_delay = peer.chat_delay = 1.0
            started = monotonic()
            asks = [asyncio.create_task(flooder.post(ASK, json={"question": "Fixture question"})) for _ in range(60)]
            checks = [asyncio.create_task(flooder.get(STATUS)) for _ in range(200)]
            seen = []
            for moment in (2.0, 8.0, 14.0):
                await asyncio.sleep(max(0, started + moment - monotonic()))
                async with server.browser() as fresh:
                    calls = {
                        "ask": (lambda: other.post(ASK, json={"question": "Fixture question"}), 3.0),
                        "status": (lambda: other.get(STATUS), 3.0),
                        "login_state": (lambda: other.get(f"{LOGIN}/state", params={"mouth_id": "cli-0"}), 1.5),
                        "new_login": (lambda: fresh.post("/api/auth/login", json={
                            "username": "ordinary-user", "password": PASSWORD}), 1.5),
                    }
                    if moment == 2.0:
                        calls["admin_disable"] = (lambda: browser.post(f"/api/admin/users/{spare}/disable"), 1.5)
                    results = dict(zip(calls, await asyncio.gather(*(timed(call, limit)
                                                                      for call, limit in calls.values()))))
                    for name, (call, limit) in calls.items():
                        assert_prompt({name: results[name]}, limit, f"questions and checks at {moment}s")
                seen.append({name: round(seconds, 2) for name, (_, seconds) in results.items()})
            print("scene 8, other user's seconds while 60 questions and 200 checks run:", seen, flush=True)
            answers = await asyncio.gather(*asks, *checks)
            for reply in answers:
                assert reply.status_code in (200, 429), reply.text
                if reply.status_code == 429:
                    assert reply.json()["code"] == "commands_busy", reply.text
            assert 1 <= sum(reply.status_code == 200 for reply in answers[:60]) <= 8
            assert peer.peak["chat"] <= 4 + 1, peer.peak
            assert peer.peak["tags"] <= 2 + 2, peer.peak
            await server.wait_for_counts(ask=EMPTY, status=EMPTY)

    asyncio.run(asyncio.wait_for(scenario(), timeout=58))


def count_fake_logins(executable):
    if Path("/proc/self/cmdline").exists():
        lines = []
        for entry in Path("/proc").glob("[0-9]*/cmdline"):
            with suppress(OSError):
                lines.append(entry.read_bytes().replace(b"\0", b" ").decode(errors="replace"))
    else:
        lines = subprocess.run(["ps", "-axo", "command"], capture_output=True, encoding="utf-8").stdout.splitlines()
    return sum(1 for line in lines if str(executable) in line and "auth login" in line)


def test_scene_16_login_starts_stop_at_four_per_user_and_thirty_two_in_all(tmp_path):
    async def scenario():
        async with running_app(tmp_path, cli_count=5) as (server, browser, _):
            executable = tmp_path / "fake-claude"
            people = []
            for index in range(9):
                person = server.browser()
                await sign_in(person, f"login-user-{index}")
                people.append(person)

            async def start(person, mouth):
                return await person.post(f"{LOGIN}/start", json={"mouth_id": f"cli-{mouth}"})

            first = [await start(people[0], mouth) for mouth in range(4)]
            assert [reply.status_code for reply in first] == [200] * 4, [reply.text for reply in first]
            fifth = await start(people[0], 4)
            assert fifth.status_code == 429 and fifth.json()["code"] == "login_busy", fifth.text
            again = await start(people[0], 0)
            assert again.status_code == 409 and again.json()["code"] == "login_in_progress", again.text

            replies = await asyncio.gather(*(start(person, mouth) for person in people[1:] for mouth in range(4)))
            granted = [reply for reply in replies if reply.status_code == 200]
            refused = [reply for reply in replies if reply.status_code == 429]
            assert len(granted) == 28 and len(refused) == 4, [reply.status_code for reply in replies]
            assert {reply.json()["code"] for reply in refused} == {"login_busy"}
            alive = count_fake_logins(executable)
            print(f"scene 16, live fake CLIs after 36 starts by 9 users: {alive}", flush=True)
            assert alive <= 32

            index = next(i for i, reply in enumerate(replies) if reply.status_code == 200)
            person, mouth = people[1 + index // 4], index % 4
            duplicate = await start(person, mouth)
            assert duplicate.status_code == 409 and duplicate.json()["code"] == "login_in_progress", duplicate.text

            handle = first[0].json()["handle"]
            cancelled = await people[0].post(f"{LOGIN}/cancel", json={"handle": handle})
            assert cancelled.status_code == 200, cancelled.text
            restarted = await start(people[0], 4)
            assert restarted.status_code == 200, restarted.text

    asyncio.run(asyncio.wait_for(scenario(), timeout=58))
