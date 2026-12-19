"""Relay routing, framing and ownership at the HTTP client boundary."""

import asyncio

import anyio
import httpx
import pytest
import respx
from starlette.requests import ClientDisconnect, Request

import main
import relay
from request_limits import CodedHTTPError, MIB
from test_proxy import API_KEY, DEMO, DEMO_IP, connected, connected_fixed


@pytest.fixture(params=["dynamic", "fixed"])
def relayed(request):
    if request.param == "fixed":
        return request.getfixturevalue("connected_fixed"), "/api/elabftw", "elabftw.test"
    return request.getfixturevalue("connected"), f"/api/proxy/{DEMO}", DEMO_IP


@pytest.mark.parametrize("method", ["GET", "POST", "PATCH"])
@pytest.mark.parametrize("media_type,payload,expected_type,disposition", [
    ("application/json; charset=utf-8", b'{  "a" : 1 }\n', "application/json", None),
    ("application/json", b'{"broken":', "application/json", None),
    ("Image/PNG", b"\x89PNG", "image/png", None),
    ("image/svg+xml", b"<svg/>", "application/octet-stream", 'attachment; filename="download"'),
])
@respx.mock
def test_relay_preserves_status_bytes_and_security_headers(
    relayed, method, media_type, payload, expected_type, disposition,
):
    browser, prefix, host = relayed
    route = respx.request(method, host=host, path="/api/v2/item").mock(
        return_value=httpx.Response(418, content=payload, headers={"Content-Type": media_type}),
    )
    options = {"content": b"abc", "headers": {"Content-Type": "image/png"}} if method != "GET" else {}
    response = browser.request(method, f"{prefix}/api/v2/item", **options)
    assert response.status_code == 418
    assert response.content == payload
    assert response.headers["Content-Length"] == str(len(payload))
    assert response.headers["Content-Type"] == expected_type
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["Cache-Control"] == "no-store"
    assert response.headers.get("Content-Disposition") == disposition
    assert response.headers.get("Content-Security-Policy") == (
        None if expected_type == "application/json" else "sandbox"
    )
    outgoing = route.calls.last.request
    assert outgoing.headers["Accept-Encoding"] == "identity"
    assert outgoing.headers["Authorization"] == API_KEY
    if method != "GET":
        assert outgoing.headers["Content-Type"] == "image/png"
        assert outgoing.headers["Content-Length"] == "3"
        assert "Transfer-Encoding" not in outgoing.headers
        assert outgoing.content == b"abc"
    assert not any(relay.open_counts().values())


@pytest.mark.parametrize("status", [204, 304])
@respx.mock
def test_relay_omits_length_for_no_content(relayed, status):
    browser, prefix, host = relayed
    respx.get(host=host, path="/api/v2/item").mock(
        return_value=httpx.Response(status, headers={"Content-Length": "50"}),
    )
    response = browser.get(f"{prefix}/api/v2/item")
    assert response.status_code == status
    assert response.content == b""
    assert "Content-Length" not in response.headers


class UnreadBody(httpx.AsyncByteStream):
    closed = False

    async def __aiter__(self):
        pytest.fail("Rejected reply was read")
        yield b""

    async def aclose(self):
        self.closed = True


@pytest.mark.parametrize("headers,code,args", [
    ({"Content-Encoding": "gzip"}, "reply_unreadable", {}),
    ({"Content-Encoding": "gzip, gzip"}, "reply_unreadable", {}),
    ({"Content-Length": str(MIB + 1)}, "reply_too_large", {"limit_mib": 1}),
])
@respx.mock
def test_relay_rejects_headers_without_reading_or_retrying(relayed, monkeypatch, headers, code, args):
    monkeypatch.setattr(main.settings, "proxy_max_body_mib", 1)
    browser, prefix, host = relayed
    stream = UnreadBody()
    route = respx.get(host=host, path="/api/v2/item").mock(
        return_value=httpx.Response(200, headers=headers, stream=stream),
    )
    response = browser.get(f"{prefix}/api/v2/item")
    assert response.status_code == 502
    assert response.json()["code"] == code
    assert response.json()["args"] == args
    assert route.call_count == 1
    assert stream.closed
    assert not any(relay.open_counts().values())


@pytest.mark.parametrize("error,status", [(httpx.ConnectError, 503), (httpx.ReadTimeout, 504), (RuntimeError, 500)])
@pytest.mark.parametrize("recovers", [True, False])
@respx.mock
def test_fixed_get_retries_until_headers(connected_fixed, monkeypatch, error, status, recovers):
    monkeypatch.setattr(main.elabftw_client, "initial_delay", 0)
    outcomes = [error("before headers"), error("before headers")]
    outcomes.append(httpx.Response(200, content=b"ok") if recovers else error("before headers"))
    route = respx.get("http://elabftw.test/api/v2/item").mock(side_effect=outcomes)
    result = connected_fixed.get("/api/elabftw/api/v2/item")
    assert result.status_code == (200 if recovers else status)
    assert route.call_count == 3


@pytest.mark.parametrize("method", ["POST", "PATCH"])
@respx.mock
def test_writes_do_not_retry(relayed, method):
    browser, prefix, host = relayed
    route = respx.request(method, host=host, path="/api/v2/item").mock(side_effect=httpx.ConnectError)
    response = browser.request(method, f"{prefix}/api/v2/item", content=b"abc")
    assert response.status_code == (500 if prefix == "/api/elabftw" else 502)
    assert route.call_count == 1
    assert not any(relay.open_counts().values())


@pytest.mark.parametrize("framing,expected", [
    ([(b"content-length", b"3")], ("3", None, b"abc")),
    ([(b"transfer-encoding", b"chunked")], (None, "chunked", b"abc")),
    ([], ("0", None, b"")),
])
def test_forward_preserves_upload_framing(framing, expected):
    async def scenario():
        parts = iter([
            {"type": "http.request", "body": b"a", "more_body": True},
            {"type": "http.request", "body": b"bc", "more_body": False},
        ])

        async def receive():
            assert framing, "An empty request should not be read"
            return next(parts)

        async def upstream(request):
            assert (request.headers.get("content-length"), request.headers.get("transfer-encoding"),
                    await request.aread()) == expected
            return httpx.Response(201, stream=UnreadBody())

        request = Request({"type": "http", "headers": framing, "state": {"limit_user": "user"}}, receive)
        response = await relay.forward(
            request, "POST", "http://example.test", {}, limit_mib=1,
            create_client=lambda: httpx.AsyncClient(transport=httpx.MockTransport(upstream)),
            map_error=pytest.fail,
        )
        await response.resources.close()
        assert not any(relay.open_counts().values())

    asyncio.run(scenario())


@pytest.mark.parametrize("framing", [(b"transfer-encoding", b"chunked"), (b"content-length", b"0")])
def test_cancelled_gate_waiters_never_read_the_upload(monkeypatch, framing):
    monkeypatch.setattr(relay, "PER_USER", 1)

    async def scenario():
        async def receive():
            pytest.fail("Upload read while waiting for a slot")

        request = Request({
            "type": "http", "headers": [framing],
            "state": {"limit_user": "user"},
        }, receive)

        def make_client():
            return httpx.AsyncClient(transport=httpx.MockTransport(
                lambda outgoing: httpx.Response(200, stream=UnreadBody()),
            ))

        first = await relay.forward(
            request, "GET", "http://example.test", {}, limit_mib=1,
            create_client=make_client, map_error=pytest.fail,
        )

        async def waiting():
            return await relay.forward(
                request, "POST", "http://example.test", {}, limit_mib=1,
                create_client=pytest.fail, map_error=pytest.fail,
            )

        waiter = asyncio.create_task(waiting())
        await asyncio.sleep(0)
        assert relay.open_counts()["waiters"] == 1
        waiter.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiter
        assert relay.open_counts()["waiters"] == 0
        monkeypatch.setattr(relay, "SLOT_WAIT_SECONDS", 0.01)
        with pytest.raises(CodedHTTPError) as failure:
            await waiting()
        assert failure.value.code == "relay_busy"
        await first.resources.close()
        assert not any(relay.open_counts().values())

    asyncio.run(scenario())


def test_disconnect_cancels_a_bodyless_waiter_and_closes_active_response(monkeypatch):
    monkeypatch.setattr(relay, "PER_USER", 1)

    async def scenario():
        waiting_disconnected = asyncio.Event()
        streaming_disconnected = asyncio.Event()
        sent_chunk = asyncio.Event()

        async def receive_disconnect(event):
            await event.wait()
            return {"type": "http.disconnect"}

        scope = {"type": "http", "headers": [], "state": {"limit_user": "user"}}

        class Body(httpx.AsyncByteStream):
            closed = False

            async def __aiter__(self):
                yield b"part"
                await anyio.sleep_forever()

            async def aclose(self):
                await anyio.sleep(0)
                self.closed = True

        body = Body()
        client = httpx.AsyncClient(transport=httpx.MockTransport(
            lambda outgoing: httpx.Response(200, stream=body),
        ))
        response = await relay.forward(
            Request(scope), "GET", "http://example.test", {}, limit_mib=1,
            create_client=lambda: client, map_error=pytest.fail,
        )
        waiter = asyncio.create_task(relay.forward(
            Request(scope, lambda: receive_disconnect(waiting_disconnected)),
            "GET", "http://example.test", {}, limit_mib=1,
            create_client=pytest.fail, map_error=pytest.fail,
        ))
        await asyncio.sleep(0)
        assert relay.open_counts()["waiters"] == 1
        waiting_disconnected.set()
        with pytest.raises(ClientDisconnect):
            await asyncio.wait_for(waiter, 1)
        assert relay.open_counts()["waiters"] == 0
        assert relay.open_counts()["slots"] == 1

        async def send(message):
            if message.get("body"):
                sent_chunk.set()
                await anyio.sleep_forever()

        streaming = asyncio.create_task(response(
            scope, lambda: receive_disconnect(streaming_disconnected), send,
        ))
        await asyncio.wait_for(sent_chunk.wait(), 1)
        streaming_disconnected.set()
        await asyncio.wait_for(streaming, 1)
        assert body.closed and client.is_closed
        assert not any(relay.open_counts().values())

    asyncio.run(scenario())


@pytest.mark.parametrize("error", [ClientDisconnect(), httpx.ReadError("failure inside receive")])
def test_relay_preserves_receive_exceptions(error):
    async def scenario():
        async def receive():
            raise error

        request = Request({
            "type": "http", "headers": [(b"transfer-encoding", b"chunked")],
            "state": {"limit_user": "user"},
        }, receive)

        async def upstream(outgoing):
            await outgoing.aread()

        with pytest.raises(type(error)) as failure:
            await relay.forward(
                request, "PATCH", "http://example.test", {}, limit_mib=1,
                create_client=lambda: httpx.AsyncClient(transport=httpx.MockTransport(upstream)),
                map_error=pytest.fail,
            )
        assert failure.value is error
        assert not any(relay.open_counts().values())

    asyncio.run(scenario())
