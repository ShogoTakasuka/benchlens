"""Check that simultaneous requests remain isolated over loopback HTTP."""

import asyncio
from contextlib import AsyncExitStack
from time import monotonic

import test_slot_scenes_uvicorn as scenes
from test_request_limits import assert_error


IDLE = {"ask": scenes.EMPTY, "ask_total": scenes.EMPTY, "ask_bytes": 0}
UPLOAD_HEADERS = "Content-Length: 1048576\r\nContent-Type: application/json\r\n"


async def sign_in_accounts(server, clients, count):
    accounts = []
    for index in range(count):
        account = await clients.enter_async_context(server.browser())
        await scenes.sign_in(account, f"fixture-user-{index}")
        accounts.append(account)
    return accounts


def test_slow_body_attack_does_not_stop_other_users_asks(tmp_path):
    async def scenario():
        async with scenes.running_app(tmp_path) as (server, other, _), AsyncExitStack() as clients:
            await scenes.sign_in(other, "ordinary-user")
            accounts = await sign_in_accounts(server, clients, 4)
            deadline = monotonic() + 9
            timeouts = 0

            async def upload(account):
                nonlocal timeouts
                while monotonic() < deadline:
                    async with server.raw(account, "POST", scenes.ASK, headers=UPLOAD_HEADERS) as (sock, loop):
                        await loop.sock_sendall(sock, b"x")
                        await asyncio.sleep(1)
                        await loop.sock_sendall(sock, b"x")
                        status, payload = await scenes.raw_reply(sock, loop)
                        assert status == 408, payload
                        timeouts += 1

            async with asyncio.TaskGroup() as group:
                uploads = [group.create_task(upload(account)) for account in accounts for _ in range(4)]
                try:
                    await server.wait_for_counts(
                        ask={"held": 16, "waiting": 0, "users": 4}, ask_total=scenes.EMPTY,
                    )
                    while monotonic() < deadline:
                        await asyncio.wait_for(scenes.expect_ask(other), 2)
                        await asyncio.sleep(1)
                    assert timeouts >= 16
                finally:
                    for task in uploads:
                        task.cancel()
            await server.wait_for_counts(**IDLE)

    asyncio.run(asyncio.wait_for(scenario(), 19))


def test_total_body_budget_refuses_over_limit_and_returns_to_zero(tmp_path, monkeypatch):
    limit = 64 * 1024
    chunk = b"x" * (8 * 1024)
    monkeypatch.setattr(scenes, "START_APP", scenes.START_APP.replace(
        "request_limits.LLM_BODY_SECONDS = 2.0",
        f"request_limits.LLM_BODY_SECONDS = 8.0\nllm_registry._ask_bytes.limit = {limit}",
    ))

    async def scenario():
        async with scenes.running_app(tmp_path) as (server, first, _), AsyncExitStack() as clients:
            await scenes.sign_in(first, "first-user")
            second, overflow = await sign_in_accounts(server, clients, 2)
            async with server.raw(first, "POST", scenes.ASK, headers=UPLOAD_HEADERS) as (left, loop):
                async with server.raw(second, "POST", scenes.ASK, headers=UPLOAD_HEADERS) as (right, _):
                    for step in range(1, 5):
                        await loop.sock_sendall(left, chunk)
                        await loop.sock_sendall(right, chunk)
                        await server.wait_for_counts(
                            ask={"held": 2, "waiting": 0, "users": 2},
                            ask_total=scenes.EMPTY, ask_bytes=2 * step * len(chunk),
                        )
                    async with server.raw(overflow, "POST", scenes.ASK, headers=UPLOAD_HEADERS) as (extra, _):
                        await loop.sock_sendall(extra, chunk)
                        status, payload = await scenes.raw_reply(extra, loop)
                        assert status == 429, payload
                        assert_error(payload, "commands_busy")
                    await server.wait_for_counts(
                        ask={"held": 2, "waiting": 0, "users": 2}, ask_total=scenes.EMPTY, ask_bytes=limit,
                    )
                await server.wait_for_counts(ask_bytes=limit // 2)
                await loop.sock_sendall(left, chunk)
                await server.wait_for_counts(
                    ask={"held": 1, "waiting": 0, "users": 1},
                    ask_total=scenes.EMPTY, ask_bytes=limit // 2 + len(chunk),
                )
            await server.wait_for_counts(**IDLE)

    asyncio.run(asyncio.wait_for(scenario(), 11))


def test_pending_login_starts_do_not_stop_status_and_cancel(tmp_path, monkeypatch):
    monkeypatch.setattr(scenes, "FAKE_CLI", scenes.FAKE_CLI.replace(
        '    print("https://claude.example.test/oauth/fixture", flush=True)\n    time.sleep(30)',
        "    time.sleep(40)",
    ))

    async def scenario():
        executable = tmp_path / "fake-claude"
        async with scenes.running_app(tmp_path, cli_count=4) as (server, other, _), AsyncExitStack() as clients:
            await scenes.sign_in(other, "ordinary-user")
            accounts = await sign_in_accounts(server, clients, 9)
            tasks = [
                asyncio.create_task(account.post(f"{scenes.LOGIN}/start", json={"mouth_id": f"cli-{mouth}"}))
                for index, account in enumerate(accounts) for mouth in range(4 if index < 7 else 2)
            ]
            try:
                await scenes.wait_for(lambda: scenes.count_fake_logins(executable) == 32, timeout=15)
                assert all(not task.done() for task in tasks)
                async with asyncio.timeout(5):
                    status, state, cancel = await asyncio.gather(
                        other.get(scenes.STATUS),
                        other.get(f"{scenes.LOGIN}/state", params={"mouth_id": "cli-0"}),
                        other.post(f"{scenes.LOGIN}/cancel", json={"handle": "missing-handle"}),
                    )
                    assert status.status_code == 200 and status.json()["enabled"] is True, status.text
                    assert state.status_code == 200, state.text
                    assert cancel.status_code == 404, cancel.text
                    assert_error(cancel.json(), "login_handle_closed")
                assert all(not task.done() for task in tasks)
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
        await scenes.wait_for(lambda: scenes.count_fake_logins(executable) == 0, timeout=2)

    asyncio.run(asyncio.wait_for(scenario(), 45))
