import asyncio
import socket
from concurrent.futures import ThreadPoolExecutor
from threading import Event, Lock, current_thread
from time import monotonic, sleep

import httpx
import pytest
import respx

import proxy_policy


EMPTY = {"held": 0, "waiting": 0, "users": 0}
REAL_RESOLVE_ADDRESSES = proxy_policy.resolve_addresses


@pytest.fixture
def resolver(fake_dns, monkeypatch):
    monkeypatch.setattr(proxy_policy, "resolve_addresses", REAL_RESOLVE_ADDRESSES)
    monkeypatch.setattr(proxy_policy, "_resolve_executor", None)
    yield proxy_policy.resolve_addresses
    executor = proxy_policy._resolve_executor
    if executor is not None:
        executor.shutdown(wait=True, cancel_futures=True)
    assert proxy_policy.resolve_gate_counts() == EMPTY


def answer(port):
    return (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.10", port))


async def resolve_as(resolve, user, host="slow.test"):
    token = proxy_policy.resolve_user.set(user)
    try:
        return await resolve(host, 443)
    finally:
        proxy_policy.resolve_user.reset(token)


async def wait_until(predicate):
    async def wait():
        while not predicate():
            await asyncio.sleep(0.001)

    await asyncio.wait_for(wait(), 2)


class BlockingDNS:
    def __init__(self):
        self.unblock = Event()
        self._lock = Lock()
        self._calls = []

    def __call__(self, host, port, *, type):
        assert type == socket.SOCK_STREAM
        assert current_thread().name.startswith("resolve")
        with self._lock:
            self._calls.append(host)
        if host != "fast.test":
            assert self.unblock.wait(8)
        return [answer(port)]

    def calls(self):
        with self._lock:
            return self._calls.copy()


def test_slow_lookups_are_limited_per_user(resolver, monkeypatch):
    dns = BlockingDNS()
    monkeypatch.setattr(socket, "getaddrinfo", dns)

    async def scenario():
        tasks = [asyncio.create_task(resolve_as(resolver, "alice")) for _ in range(50)]
        try:
            expected = {"held": 2, "waiting": 48, "users": 1}
            await wait_until(lambda: proxy_policy.resolve_gate_counts() == expected)
            await wait_until(lambda: dns.calls().count("slow.test") == 2)
            result = await asyncio.wait_for(resolve_as(resolver, "bob", "fast.test"), 2)
            assert result == ["93.184.216.10"]
            assert dns.calls().count("slow.test") == 2
        finally:
            dns.unblock.set()
            await asyncio.gather(*tasks)
        assert dns.calls().count("slow.test") == 50
        assert proxy_policy.resolve_gate_counts() == EMPTY

    asyncio.run(scenario())


def test_anonymous_lookups_use_all_global_slots(resolver, monkeypatch):
    dns = BlockingDNS()
    monkeypatch.setattr(socket, "getaddrinfo", dns)

    async def scenario():
        tasks = [asyncio.create_task(resolver("slow.test", 443)) for _ in range(16)]
        tasks.append(asyncio.create_task(resolve_as(resolver, "alice", "fast.test")))
        try:
            expected = {"held": 16, "waiting": 1, "users": 1}
            await wait_until(lambda: proxy_policy.resolve_gate_counts() == expected)
            await wait_until(lambda: dns.calls().count("slow.test") == 16)
            assert "fast.test" not in dns.calls()
            assert not tasks[-1].done()
        finally:
            dns.unblock.set()
            await asyncio.gather(*tasks)
        assert dns.calls().count("fast.test") == 1
        assert proxy_policy.resolve_gate_counts() == EMPTY

    asyncio.run(scenario())


def test_success_preserves_resolver_order_and_removes_duplicates(resolver, monkeypatch):
    def getaddrinfo(host, port, *, type):
        assert (host, port, type) == ("order.test", 8443, socket.SOCK_STREAM)
        first = (socket.AF_INET6, type, 6, "", ("2606:4700::1111", port, 0, 0))
        return [first, answer(port), first]

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    assert asyncio.run(resolver("order.test", 8443)) == ["2606:4700::1111", "93.184.216.10"]
    assert proxy_policy.resolve_gate_counts() == EMPTY


@pytest.mark.parametrize("error", [socket.gaierror, UnicodeError])
def test_dns_failure_releases_slot(resolver, monkeypatch, error):
    def getaddrinfo(*args, **kwargs):
        raise error("DNS failed")

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    with pytest.raises(proxy_policy.TargetRefused, match="could not be resolved$"):
        asyncio.run(resolver("missing.test", 443))
    assert proxy_policy.resolve_gate_counts() == EMPTY


def test_submit_failure_releases_slot(resolver, monkeypatch):
    executor = ThreadPoolExecutor()
    executor.shutdown()
    monkeypatch.setattr(proxy_policy, "_resolve_executor", executor)
    with pytest.raises(RuntimeError, match="cannot schedule new futures"):
        asyncio.run(resolver("unused.test", 443))
    assert proxy_policy.resolve_gate_counts() == EMPTY


def test_timeout_includes_queue(resolver, monkeypatch):
    dns = BlockingDNS()
    monkeypatch.setattr(socket, "getaddrinfo", dns)

    async def scenario():
        holders = [asyncio.create_task(resolve_as(resolver, "alice")) for _ in range(2)]
        try:
            await wait_until(lambda: dns.calls() == ["slow.test", "slow.test"])
            monkeypatch.setattr(proxy_policy, "RESOLVE_TIMEOUT", 0.02)
            with pytest.raises(proxy_policy.TargetRefused, match="could not be resolved in time$"):
                await resolve_as(resolver, "alice", "queued.test")
            assert dns.calls() == ["slow.test", "slow.test"]
            assert proxy_policy.resolve_gate_counts() == {"held": 2, "waiting": 0, "users": 1}
        finally:
            dns.unblock.set()
            await asyncio.gather(*holders)
        assert proxy_policy.resolve_gate_counts() == EMPTY

    asyncio.run(scenario())


def test_running_work_keeps_slot_after_timeout(resolver, monkeypatch):
    dns = BlockingDNS()
    monkeypatch.setattr(socket, "getaddrinfo", dns)
    monkeypatch.setattr(proxy_policy, "RESOLVE_TIMEOUT", 0.2)

    async def scenario():
        try:
            with pytest.raises(proxy_policy.TargetRefused, match="could not be resolved in time$"):
                await resolve_as(resolver, "alice")
            assert dns.calls() == ["slow.test"]
            assert proxy_policy.resolve_gate_counts() == {"held": 1, "waiting": 0, "users": 1}
        finally:
            dns.unblock.set()
        await wait_until(lambda: proxy_policy.resolve_gate_counts() == EMPTY)

    asyncio.run(scenario())


def test_cancelling_before_worker_starts_releases_slot(resolver, monkeypatch):
    # Keep submitted work in the executor's queue until it can be cancelled.
    executor = ThreadPoolExecutor(max_workers=1)
    unblock = Event()
    blocker = executor.submit(unblock.wait, 8)
    monkeypatch.setattr(proxy_policy, "_resolve_executor", executor)
    futures = []
    submit = executor.submit

    def record_submission(*args, **kwargs):
        future = submit(*args, **kwargs)
        futures.append(future)
        return future

    def getaddrinfo(*args, **kwargs):
        pytest.fail("Cancelled DNS work started")

    monkeypatch.setattr(executor, "submit", record_submission)
    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)

    async def scenario():
        task = asyncio.create_task(resolve_as(resolver, "alice"))
        await wait_until(lambda: len(futures) == 1)
        assert proxy_policy.resolve_gate_counts()["held"] == 1
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert futures[0].cancelled()
        assert proxy_policy.resolve_gate_counts() == EMPTY

    try:
        asyncio.run(scenario())
    finally:
        unblock.set()
        assert blocker.result(timeout=2)


def test_profile_creation_uses_authenticated_users_slot(resolver, logged_in, monkeypatch):
    dns = BlockingDNS()
    monkeypatch.setattr(socket, "getaddrinfo", dns)

    def create_profile(index):
        return logged_in.post("/api/profiles", json={
            "name": f"Profile {index}",
            "server_url": f"https://profile-{index}.test",
            "api_key": "test-key",
        })

    with ThreadPoolExecutor(max_workers=3) as requests:
        responses = [requests.submit(create_profile, index) for index in range(3)]
        try:
            deadline = monotonic() + 3
            expected = {"held": 2, "waiting": 1, "users": 1}
            while proxy_policy.resolve_gate_counts() != expected and monotonic() < deadline:
                sleep(0.001)
            assert proxy_policy.resolve_gate_counts() == expected
        finally:
            dns.unblock.set()
        for response in responses:
            result = response.result(timeout=5)
            assert result.status_code == 200, result.text
    assert len(dns.calls()) == 3
    assert proxy_policy.resolve_gate_counts() == EMPTY


@respx.mock
def test_active_profile_proxy_resolves_under_authenticated_user(resolver, logged_in, monkeypatch):
    def getaddrinfo(host, port, *, type):
        assert host == "profile.test"
        assert proxy_policy.resolve_gate_counts() == {"held": 1, "waiting": 0, "users": 1}
        return [answer(port)]

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    profile = logged_in.post("/api/profiles", json={
        "name": "Profile",
        "server_url": "https://profile.test",
        "api_key": "test-key",
    })
    assert profile.status_code == 200, profile.text
    connected = logged_in.post(f"/api/profiles/{profile.json()['id']}/connect")
    assert connected.status_code == 200, connected.text
    upstream = respx.get("https://93.184.216.10/api/v2/info").mock(
        return_value=httpx.Response(200, json={})
    )
    proxied = logged_in.get("/api/proxy/https%3A%2F%2Fprofile.test/api/v2/info")
    assert proxied.status_code == 200, proxied.text
    assert upstream.called
    assert proxy_policy.resolve_gate_counts() == EMPTY
