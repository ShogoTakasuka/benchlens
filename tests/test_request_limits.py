"""Request limits at the ASGI boundary and through the application."""

import asyncio
import base64
import json
import logging
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
from urllib.parse import quote

from fastapi import HTTPException
import httpx
import pytest
import respx

from conftest import TEST_SECRET
import main
from models import Profile
import profiles_router
import proxy_policy
import request_limits as limits
from test_proxy import DEMO_IP, connected, connected_fixed


DEMO_URL = "https://demo.elabftw.net"
API_PATH = "/api/v2/experiments"
PROXY_PATH = f"/api/proxy/{quote(DEMO_URL, safe='')}{API_PATH}"
KINDS = [
    pytest.param(PROXY_PATH, limits.MIB, "upload_too_large", {"limit_mib": 1}, "upload_stalled", id="relay"),
    pytest.param("/api/llm/ask", limits.LLM_BODY_LIMIT, "context_too_large", {}, "timeout", id="llm"),
    pytest.param("/api/auth/login", limits.OTHER_BODY_LIMIT, "request_too_large", {}, "upload_stalled", id="other"),
]


async def unexpected_call(*args):
    pytest.fail("Unexpected ASGI call")


def scope_for(path="/api/auth/login", *headers):
    return {"type": "http", "path": path, "headers": list(headers)}


def chunked_scope(path="/api/auth/login"):
    return scope_for(path, (b"transfer-encoding", b"chunked"))


def chunk(body, more_body=False):
    return {"type": "http.request", "body": body, "more_body": more_body}


def run_middleware(app, scope, receive=unexpected_call):
    messages = []

    async def send(message):
        messages.append(message)

    asyncio.run(limits.BodyLimitMiddleware(app, limits.MIB)(scope, receive, send))
    return messages


def assert_error(body, code, args=None):
    assert set(body) == {"detail", "code", "args"}
    assert isinstance(body["detail"], str) and body["detail"]
    assert body["code"] == code
    assert body["args"] == ({} if args is None else args)


@pytest.mark.parametrize("path,limit,code,args,stall_code", KINDS)
def test_oversized_content_length_is_rejected_without_reading(path, limit, code, args, stall_code):
    scope = scope_for(path, (b"content-length", str(limit + 1).encode()))
    start, body = run_middleware(unexpected_call, scope)
    assert start["type"] == "http.response.start" and start["status"] == 413
    headers = dict(start["headers"])
    assert headers[b"x-content-type-options"] == b"nosniff"
    assert b"connection" not in headers
    assert_error(json.loads(body["body"]), code, args)


@pytest.mark.parametrize("path,limit,code,args,stall_code", KINDS)
@pytest.mark.parametrize(
    "headers",
    [
        [(b"content-length", b"5"), (b"transfer-encoding", b"chunked")],
        [(b"Content-Length", b"5"), (b"Transfer-Encoding", b"chunked")],
        [(b"content-length", b"5"), (b"content-length", b"5"), (b"x", b"1"), (b"transfer-encoding", b"identity"), (b"transfer-encoding", b"chunked")],
    ],
    ids=["plain", "mixed-case", "repeated-names"],
)
def test_content_length_with_transfer_encoding_is_refused_and_closed(path, limit, code, args, stall_code, headers):
    calls = []

    async def app(*args):
        calls.append(args)

    start, body = run_middleware(app, scope_for(path, *headers))
    assert not calls
    assert start["type"] == "http.response.start" and start["status"] == 400
    reply = dict(start["headers"])
    assert reply[b"content-type"] == b"application/json"
    assert reply[b"connection"] == b"close"
    assert reply[b"x-content-type-options"] == b"nosniff"
    assert reply[b"content-length"] == str(len(body["body"])).encode()
    assert_error(json.loads(body["body"]), "ambiguous_length")


@pytest.mark.parametrize("headers", [[(b"content-length", b"5")], [(b"transfer-encoding", b"chunked")]], ids=["length-only", "chunked-only"])
def test_single_length_form_still_reaches_the_app(headers):
    calls = []

    async def app(scope, receive, send):
        calls.append(scope)
        await send({"type": "http.response.start", "status": 204, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    start, _ = run_middleware(app, scope_for("/api/auth/login", *headers))
    assert calls and start["status"] == 204
    assert b"connection" not in dict(start["headers"])


@pytest.mark.parametrize("path,limit,code,args,stall_code", KINDS)
@pytest.mark.parametrize("extra", [0, 1], ids=["exact-limit", "one-byte-over"])
def test_chunked_body_is_counted_across_chunks(path, limit, code, args, stall_code, extra):
    first = chunk(b"a" * (limit - 1), more_body=True)
    last = chunk(b"b" * (1 + extra))
    messages = iter([first, last])

    async def receive():
        return next(messages)

    async def app(scope, receive, send):
        assert await receive() is first
        if not extra:
            assert await receive() is last
            return
        with pytest.raises(limits.BodyTooLarge) as error:
            await receive()
        assert isinstance(error.value, HTTPException)
        assert error.value.status_code == 413 and error.value.limit_name == "body_too_large"
        assert_error(limits.error_body(error.value), code, args)

    run_middleware(app, chunked_scope(path), receive)


@pytest.mark.parametrize("error_type", [limits.BodyTooLarge, limits.BodyStalled])
def test_receive_continues_without_counting_or_timing_after_error(monkeypatch, error_type):
    monkeypatch.setattr(limits, "RECEIVE_IDLE_SECONDS", 0.1)
    messages = iter([
        chunk(b"x" * (limits.OTHER_BODY_LIMIT + 1), more_body=True),
        chunk(b"remainder", more_body=True),
        chunk(b"end"),
    ])

    async def receive():
        message = next(messages)
        if len(message["body"]) <= limits.OTHER_BODY_LIMIT or error_type is limits.BodyStalled:
            await asyncio.sleep(0.15)
        return message

    async def app(scope, receive, send):
        with pytest.raises(error_type):
            await receive()
        assert await receive() == chunk(b"remainder", more_body=True)
        assert await receive() == chunk(b"end")

    run_middleware(app, chunked_scope(), receive)


def test_oversized_body_after_response_start_stays_disconnected(monkeypatch):
    logged = []
    monkeypatch.setattr(limits, "note_limit", lambda name, user=None: logged.append((name, user)))
    messages = iter([chunk(b"x" * limits.OTHER_BODY_LIMIT, more_body=True), chunk(b"y")])
    scope = chunked_scope()
    scope["state"] = {"limit_user": "sample-public-id"}

    async def receive():
        return next(messages)

    async def app(scope, receive, send):
        assert (await receive())["more_body"]
        await send({"type": "http.response.start", "status": 200, "headers": []})
        for _ in range(3):
            assert await receive() == {"type": "http.disconnect"}

    run_middleware(app, scope, receive)
    assert logged == [("body_too_large", "sample-public-id")]


@pytest.mark.parametrize("path,limit,code,args,stall_code", KINDS)
def test_incomplete_body_times_out_with_kind_specific_code(monkeypatch, path, limit, code, args, stall_code):
    monkeypatch.setattr(limits, "RECEIVE_IDLE_SECONDS", 0.1)
    messages = iter([chunk(b"a", more_body=True), chunk(b"b")])

    async def receive():
        message = next(messages)
        if not message["more_body"]:
            await asyncio.sleep(1)
        return message

    async def app(scope, receive, send):
        assert await receive() == chunk(b"a", more_body=True)
        with pytest.raises(limits.BodyStalled) as error:
            await receive()
        assert isinstance(error.value, HTTPException)
        assert error.value.status_code == 408 and error.value.limit_name == "body_stalled"
        assert_error(limits.error_body(error.value), stall_code)

    run_middleware(app, chunked_scope(path), receive)


@pytest.mark.parametrize("response_started", [False, True], ids=["body-complete", "response-started"])
def test_receive_idle_deadline_ends_when_body_finishes_or_response_starts(monkeypatch, response_started):
    monkeypatch.setattr(limits, "RECEIVE_IDLE_SECONDS", 0.1)
    first = chunk(b"a", more_body=response_started)
    disconnect = {"type": "http.disconnect"}
    messages = iter([first, disconnect])

    async def receive():
        message = next(messages)
        if message is disconnect:
            await asyncio.sleep(0.15)
        return message

    async def app(scope, receive, send):
        assert await receive() is first
        if response_started:
            await send({"type": "http.response.start", "status": 200, "headers": []})
        assert await receive() is disconnect

    run_middleware(app, chunked_scope(), receive)


@pytest.mark.parametrize("more_body", [False, True])
def test_large_response_is_sliced_and_final_slice_keeps_more_body(more_body):
    body = bytes(range(256)) * 800

    async def app(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": body, "more_body": more_body})

    _, *pieces = run_middleware(app, scope_for("/health"))
    assert all(piece["type"] == "http.response.body" for piece in pieces)
    assert [len(piece["body"]) for piece in pieces] == [64 * 1024] * 3 + [8 * 1024]
    assert [piece["more_body"] for piece in pieces] == [True, True, True, more_body]
    assert b"".join(piece["body"] for piece in pieces) == body


def test_blocked_response_body_send_times_out(monkeypatch):
    monkeypatch.setattr(limits, "SEND_IDLE_SECONDS", 0.1)

    async def app(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"response"})

    async def send(message):
        if message["type"] == "http.response.body":
            await asyncio.sleep(1)

    with pytest.raises(TimeoutError):
        middleware = limits.BodyLimitMiddleware(app, limits.MIB)
        asyncio.run(middleware(scope_for("/health"), unexpected_call, send))


@pytest.mark.parametrize("scope_type", ["lifespan", "websocket"])
def test_non_http_scope_and_callbacks_pass_through_unchanged(scope_type):
    scope = {"type": scope_type}

    async def app(actual_scope, receive, send):
        assert actual_scope is scope
        assert receive is unexpected_call
        assert send is unexpected_call
        return "passed through"

    middleware = limits.BodyLimitMiddleware(app, limits.MIB)
    assert asyncio.run(middleware(scope, unexpected_call, unexpected_call)) == "passed through"


def test_limit_logging_counts_each_name_and_truncates_user(monkeypatch, caplog):
    now = 100.0
    monkeypatch.setattr(limits, "_now", lambda: now)
    monkeypatch.setattr(limits, "_limit_counts", {})
    caplog.set_level(logging.WARNING, logger=limits.__name__)

    limits.note_limit("body_too_large", "abcdefgh-hidden")
    assert caplog.messages == ["limit hit: name=body_too_large count=1 user=abcdefgh"]
    now = 130.0
    limits.note_limit("body_too_large")
    now = 159.0
    limits.note_limit("body_too_large")
    assert len(caplog.records) == 1
    limits.note_limit("body_stalled")
    assert caplog.messages[-1] == "limit hit: name=body_stalled count=1 user=-"
    now = 160.0
    limits.note_limit("body_too_large")
    assert caplog.messages[-1] == "limit hit: name=body_too_large count=3 user=-"
    limits.note_limit("body_stalled")
    assert len(caplog.records) == 3
    now = 219.0
    limits.note_limit("body_stalled", "qrstuvwx-hidden")
    assert caplog.messages[-1] == "limit hit: name=body_stalled count=2 user=qrstuvwx"
    assert len(caplog.records) == 4


def test_anonymous_login_content_length_limit_keeps_nosniff(client):
    response = client.post("/api/auth/login", headers={"Content-Length": str(64 * 1024 + 1)})
    assert response.status_code == 413
    assert_error(response.json(), "request_too_large")
    assert response.headers["X-Content-Type-Options"] == "nosniff"


@pytest.mark.parametrize("path", ["/api/llm/ask", "/api/llm/extract"])
def test_llm_checks_size_then_login_before_parsing_body(client, path):
    response = client.post(path, content=b"{", headers={"Content-Type": "application/json"})
    assert response.status_code == 401, response.text
    response = client.post(path, headers={"Content-Length": str(32 * limits.MIB + 1)})
    assert response.status_code == 413
    assert_error(response.json(), "context_too_large")


def test_llm_body_limit_allows_base64_for_a_16_mib_image(logged_in):
    image = base64.b64encode(bytes(16 * limits.MIB)).decode("ascii")
    body = json.dumps({"question": "What is shown?", "images": [image]}).encode()
    assert 22_000_000 <= len(body) < 23_000_000
    assert len(body) < limits.LLM_BODY_LIMIT
    response = logged_in.post("/api/llm/ask", content=body, headers={"Content-Type": "application/json"})
    assert response.status_code == 400, response.text
    assert response.json()["code"] == "image_type_unsupported"


@pytest.mark.parametrize("method,path,field", [
    ("POST", "/api/profiles", "name"),
    ("PUT", "/api/llm/choice", "id"),
])
def test_validation_errors_omit_submitted_values(logged_in, method, path, field):
    marker = "submitted-value-marker"
    if field == "name":
        body = {"name": {"value": marker}, "server_url": DEMO_URL, "api_key": "test-key"}
    else:
        body = {"id": [marker]}
    response = logged_in.request(method, path, json=body)
    assert response.status_code == 422, response.text
    assert marker not in response.text
    errors = response.json()["detail"]
    assert errors and all(set(error) == {"loc", "msg", "type"} for error in errors)
    assert any(error["loc"] == ["body", field] for error in errors)


def isolated_app(tmp_path):
    """The database and salt live beside the copied modules."""
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    root = Path(__file__).resolve().parent.parent
    for source in root.glob("*.py"):
        shutil.copyfile(source, app_dir / source.name)
    shutil.copytree(root / "llm_mouths", app_dir / "llm_mouths", ignore=shutil.ignore_patterns("__pycache__"))
    env = {
        name: value for name, value in os.environ.items()
        if name in {"PATH", "LANG", "LC_ALL", "TMPDIR"}
    }
    env.update(JWT_SECRET=TEST_SECRET, PYTHONIOENCODING="utf-8")
    return app_dir, env


@pytest.mark.parametrize("value", ["0", "-1", "abc", "1.5", "", "1e2", "7", "007"])
def test_proxy_size_setting_requires_a_positive_decimal_integer(tmp_path, value):
    app_dir, env = isolated_app(tmp_path)
    source = """
import sys

try:
    import main
except SystemExit as exc:
    sys.stderr.write(str(exc))
    sys.exit(23)
assert main.settings.proxy_max_body_mib == 7
"""
    result = subprocess.run(
        [sys.executable, "-c", source], cwd=app_dir, env={**env, "PROXY_MAX_BODY_MIB": value},
        capture_output=True, encoding="utf-8", timeout=20,
    )
    if value in {"7", "007"}:
        assert result.returncode == 0, result.stderr
    else:
        assert result.returncode == 23, result.stderr
        english, japanese = result.stderr.strip().splitlines()[-2:]
        assert "PROXY_MAX_BODY_MIB" in english and "integer of at least 1" in english
        assert "PROXY_MAX_BODY_MIB" in japanese and "1 以上の整数" in japanese


def profile_payload(name="Connection", api_key="test-key"):
    return {"name": name, "server_url": DEMO_URL, "api_key": api_key}


def saved_profiles(client):
    response = client.get("/api/profiles")
    assert response.status_code == 200, response.text
    return response.json()


@pytest.fixture
def limit_calls(monkeypatch):
    calls = []
    monkeypatch.setattr(limits, "note_limit", lambda name, user=None: calls.append((name, user)))
    return calls


def test_profile_key_accepts_256_characters_and_rejects_257_without_saving(logged_in, limit_calls):
    response = logged_in.post("/api/profiles", json=profile_payload("Accepted", "k" * 256))
    assert response.status_code == 200, response.text
    response = logged_in.post("/api/profiles", json=profile_payload("Rejected", "k" * 257))
    assert response.status_code == 400
    assert_error(response.json(), "api_key_too_long")
    assert [profile["name"] for profile in saved_profiles(logged_in)] == ["Accepted"]
    [(name, public_id)] = limit_calls
    assert name == "api_key_too_long" and public_id and len(public_id) > 8


def test_profile_count_limit_is_per_user(logged_in, limit_calls):
    for index in range(20):
        response = logged_in.post("/api/profiles", json=profile_payload(f"Connection {index}"))
        assert response.status_code == 200, response.text
    response = logged_in.post("/api/profiles", json=profile_payload("Over the limit"))
    assert response.status_code == 409
    assert_error(response.json(), "profile_limit")
    assert len(saved_profiles(logged_in)) == 20
    [(name, public_id)] = limit_calls
    assert name == "profile_limit" and public_id and len(public_id) > 8

    logged_in.cookies.clear()
    account = {"username": "bob", "password": "another-test-password"}
    for path in ("/api/auth/register", "/api/auth/login"):
        response = logged_in.post(path, json=account)
        assert response.status_code == 200, response.text
    assert saved_profiles(logged_in) == []
    response = logged_in.post("/api/profiles", json=profile_payload("Second user's connection"))
    assert response.status_code == 200, response.text
    assert len(saved_profiles(logged_in)) == 1


def asgi_browser(client):
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=main.app), base_url=client.base_url, cookies=client.cookies,
    )


@pytest.mark.parametrize("existing_count", [0, 3], ids=["empty", "existing-profiles"])
def test_concurrent_profile_creation_respects_total_limit(logged_in, existing_count):
    existing_ids = set()
    for index in range(existing_count):
        response = logged_in.post("/api/profiles", json=profile_payload(f"Existing {index}"))
        assert response.status_code == 200, response.text
        existing_ids.add(response.json()["id"])

    async def create_profiles():
        async with asgi_browser(logged_in) as browser:
            return await asyncio.gather(*(
                browser.post("/api/profiles", json=profile_payload(f"Concurrent {index}"))
                for index in range(30)
            ))

    responses = asyncio.run(create_profiles())
    assert sorted(response.status_code for response in responses) == (
        [200] * (20 - existing_count) + [409] * (10 + existing_count)
    )
    created_ids = {r.json()["id"] for r in responses if r.status_code == 200}
    for response in responses:
        if response.status_code == 409:
            assert_error(response.json(), "profile_limit")
    profiles = saved_profiles(logged_in)
    assert len(profiles) == 20
    assert {profile["id"] for profile in profiles} == existing_ids | created_ids


@respx.mock
def test_legacy_long_key_and_extra_profiles_remain_usable(logged_in):
    user = logged_in.get("/api/auth/me")
    assert user.status_code == 200, user.text
    user_id = user.json()["id"]
    legacy_key = "k" * 5000

    async def add_legacy_profiles():
        encryption = profiles_router.crypto_utils
        async with profiles_router.db_manager.get_session(write=True) as db:
            db.add_all([
                Profile(
                    user_id=user_id, name=f"Legacy {index}", server_url=DEMO_URL,
                    api_key_encrypted=encryption.encrypt_api_key(legacy_key if index == 0 else "old-key"),
                    display_order=index,
                )
                for index in range(25)
            ])

    asyncio.run(add_legacy_profiles())
    profiles = saved_profiles(logged_in)
    assert len(profiles) == 25
    profile_id = next(profile["id"] for profile in profiles if profile["name"] == "Legacy 0")
    profile_url = f"/api/profiles/{profile_id}"
    response = logged_in.post(profile_url + "/connect")
    assert response.status_code == 200, response.text
    upstream = respx.get(host=DEMO_IP, path=API_PATH).mock(
        return_value=httpx.Response(200, json=[]),
    )
    response = logged_in.get(PROXY_PATH)
    assert response.status_code == 200, response.text
    assert upstream.calls.last.request.headers["Authorization"] == legacy_key

    response = logged_in.put(profile_url + "/order", json={"display_order": 100})
    assert response.status_code == 200, response.text
    assert saved_profiles(logged_in)[-1]["id"] == profile_id
    response = logged_in.post("/api/profiles", json=profile_payload("New connection"))
    assert response.status_code == 409
    assert_error(response.json(), "profile_limit")

    for profile in saved_profiles(logged_in)[:5]:
        response = logged_in.delete(f"/api/profiles/{profile['id']}")
        assert response.status_code == 200, response.text
    response = logged_in.delete(profile_url)
    assert response.status_code == 200, response.text
    assert len(saved_profiles(logged_in)) == 19
    response = logged_in.post("/api/profiles", json=profile_payload("New connection"))
    assert response.status_code == 200, response.text
    assert len(saved_profiles(logged_in)) == 20


@respx.mock
def test_dynamic_proxy_forwards_30_mib_upload_unchanged(connected):
    body = bytes(range(256)) * (30 * limits.MIB // 256)
    upstream = respx.post(host=DEMO_IP, path=API_PATH).mock(
        return_value=httpx.Response(201, json={"id": 1}),
    )
    response = connected.post(PROXY_PATH, content=body, headers={"Content-Type": "application/octet-stream"})
    assert response.status_code == 201, response.text
    request = upstream.calls.last.request
    assert request.headers["Content-Type"] == "application/octet-stream"
    assert len(request.content) == 30 * limits.MIB
    assert request.content == body


@respx.mock
@pytest.mark.parametrize("client_fixture,path,upstream", [
    ("connected", PROXY_PATH, f"https://{DEMO_IP}{API_PATH}"),
    ("connected_fixed", f"/api/elabftw{API_PATH}", f"http://elabftw.test{API_PATH}"),
], ids=["dynamic", "fixed"])
def test_proxy_delivers_40_mib_response_unchanged(request, client_fixture, path, upstream):
    browser = request.getfixturevalue(client_fixture)
    body = bytes(range(256)) * (40 * limits.MIB // 256)
    route = respx.get(upstream).mock(
        return_value=httpx.Response(200, content=body, headers={"Content-Type": "application/octet-stream"}),
    )
    response = browser.get(path)
    assert response.status_code == 200
    assert route.called
    assert len(response.content) == 40 * limits.MIB
    assert response.content == body


@respx.mock
def test_32_parallel_images_arrive_with_slow_dns(connected, fake_dns, monkeypatch):
    resolve = proxy_policy.resolve_addresses
    queries = []

    async def slow_resolve(host, port):
        queries.append(host)
        await asyncio.sleep(0.3)
        return await resolve(host, port)

    monkeypatch.setattr(proxy_policy, "resolve_addresses", slow_resolve)
    routes = []
    # A 1-by-1, 24-bit BMP with a distinct pixel for each response.
    file_header = struct.pack("<2sIHHI", b"BM", 58, 0, 0, 54)
    image_header = struct.pack("<IiiHHIIiiII", 40, 1, 1, 1, 24, 0, 4, 0, 0, 0, 0)
    images = [file_header + image_header + bytes([0, 0, index, 0]) for index in range(32)]
    for index, image in enumerate(images):
        route = respx.get(host=DEMO_IP, path=f"{API_PATH}/1/uploads/{index}").mock(
            return_value=httpx.Response(200, content=image, headers={"Content-Type": "image/bmp"}),
        )
        routes.append(route)

    async def fetch_images():
        async with asgi_browser(connected) as browser:
            return await asyncio.gather(*(
                browser.get(f"{PROXY_PATH}/1/uploads/{index}") for index in range(len(images))
            ))

    responses = asyncio.run(fetch_images())
    assert [response.status_code for response in responses] == [200] * 32
    assert [response.content for response in responses] == images
    assert all(response.headers["Content-Type"] == "image/bmp" for response in responses)
    assert all(route.call_count == 1 for route in routes)
    assert queries
