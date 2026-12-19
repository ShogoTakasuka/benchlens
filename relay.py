"""Stream authenticated eLabFTW requests and replies."""

import asyncio
import logging

import anyio
import httpx
from fastapi import HTTPException
from starlette.requests import ClientDisconnect
from starlette.responses import StreamingResponse

import request_limits

PER_USER = 32
SLOT_WAIT_SECONDS = 30.0

logger = logging.getLogger(__name__)
_users = {}
_open_upstreams = 0
_open_clients = 0

# Upstream bytes are never served inline under the app's origin with a type
# the upstream chose: a user-uploaded HTML or SVG attachment would otherwise
# run script as the app. Only JSON and plain raster images pass through with
# their type; everything else becomes a download. Nothing is cacheable: these
# are authenticated bytes, and the browser's HTTP cache outlives a logout (the
# frontend keeps its own per-connection cache for the session).
_INLINE_IMAGE_TYPES = frozenset({
    "image/jpeg", "image/png", "image/gif", "image/webp", "image/bmp", "image/avif",
})
_UPSTREAM_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "sandbox",
    "Cache-Control": "no-store",
}


class _UserGate:
    def __init__(self):
        self.slots = asyncio.Semaphore(PER_USER)
        self.holders = 0
        self.waiters = 0


def open_counts():
    return {
        "users": len(_users),
        "slots": sum(gate.holders for gate in _users.values()),
        "waiters": sum(gate.waiters for gate in _users.values()),
        "upstream_open": _open_upstreams,
        "clients_open": _open_clients,
    }


def _discard_idle_gate(user, gate):
    if not gate.holders and not gate.waiters:
        del _users[user]


def _is_chunked(request):
    return any(value.strip().lower() == "chunked"
               for value in request.headers.get("transfer-encoding", "").split(","))


async def _take_slot(request, user):
    gate = _users.get(user)
    if gate is None:
        gate = _users[user] = _UserGate()

    if not gate.slots.locked():
        await gate.slots.acquire()
        gate.holders += 1
        return gate

    gate.waiters += 1
    acquired = False
    disconnected = False
    try:
        try:
            async with asyncio.timeout(SLOT_WAIT_SECONDS):
                # ASGI delivers upload bytes and disconnect through the same receive call.
                if "content-length" in request.headers or _is_chunked(request):
                    await gate.slots.acquire()
                    acquired = True
                else:
                    async with anyio.create_task_group() as group:
                        async def watch_disconnect():
                            nonlocal disconnected
                            while (await request.receive())["type"] != "http.disconnect":
                                pass
                            disconnected = True
                            group.cancel_scope.cancel()

                        group.start_soon(watch_disconnect)
                        await gate.slots.acquire()
                        acquired = True
                        group.cancel_scope.cancel()
                    if disconnected:
                        raise ClientDisconnect()
        except TimeoutError:
            raise request_limits.CodedHTTPError(
                503, "BenchLens is busy right now. Please wait a moment and try again.",
                "relay_busy", {}, headers={"Retry-After": "5"}, limit_name="relay_busy",
            ) from None
    except BaseException:
        if acquired:
            gate.slots.release()
        raise
    else:
        gate.holders += 1
        return gate
    finally:
        gate.waiters -= 1
        _discard_idle_gate(user, gate)


class _RelayResources:
    def __init__(self, user, gate):
        self.user = user
        self.gate = gate
        self.upstream = None
        self.client = None

    def own_client(self, client):
        global _open_clients
        self.client = client
        _open_clients += 1

    def own_upstream(self, upstream):
        global _open_upstreams
        self.upstream = upstream
        _open_upstreams += 1

    async def close(self):
        global _open_upstreams, _open_clients
        gate, self.gate = self.gate, None
        if gate is None:
            return
        with anyio.CancelScope(shield=True):
            try:
                if self.upstream is not None:
                    try:
                        await self.upstream.aclose()
                    except Exception:
                        logger.warning("Failed to close relay response")
                    finally:
                        _open_upstreams -= 1
            finally:
                try:
                    if self.client is not None:
                        try:
                            await self.client.aclose()
                        except Exception:
                            logger.warning("Failed to close relay client")
                        finally:
                            _open_clients -= 1
                finally:
                    gate.holders -= 1
                    gate.slots.release()
                    _discard_idle_gate(self.user, gate)


class ReplyTooLarge(Exception):
    pass


class RelayResponse(StreamingResponse):
    def __init__(self, resources, limit_bytes, media_type, headers):
        self.resources = resources
        self.limit_bytes = limit_bytes
        super().__init__(
            self._body(), status_code=resources.upstream.status_code,
            media_type=media_type, headers=headers,
        )

    async def _body(self):
        total = 0
        async for chunk in self.resources.upstream.aiter_raw():
            total += len(chunk)
            if total > self.limit_bytes:
                request_limits.note_limit("reply_too_large", self.resources.user)
                raise ReplyTooLarge("Relay reply exceeded the byte limit")
            yield chunk

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            await self.resources.close()


def _reply(resources, limit_mib):
    upstream = resources.upstream
    encoding = upstream.headers.get("content-encoding", "identity").strip().lower()
    if encoding != "identity":
        raise request_limits.CodedHTTPError(
            502, "BenchLens could not read the reply from eLabFTW. Tell your administrator.",
            "reply_unreadable", {}, limit_name="reply_unreadable",
        )
    limit_bytes = limit_mib * request_limits.MIB
    length = upstream.headers.get("content-length")
    if length is not None and length.isdigit() and int(length) > limit_bytes:
        raise request_limits.CodedHTTPError(
            502, f"The reply from eLabFTW is too large (limit {limit_mib} MiB). "
            "Open large files in eLabFTW itself.",
            "reply_too_large", {"limit_mib": limit_mib}, limit_name="reply_too_large",
        )

    media_type = upstream.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    headers = dict(_UPSTREAM_HEADERS)
    if media_type == "application/json":
        del headers["Content-Security-Policy"]
    elif media_type not in _INLINE_IMAGE_TYPES:
        media_type = "application/octet-stream"
        headers["Content-Disposition"] = 'attachment; filename="download"'
    if length is not None and upstream.status_code not in (204, 304):
        headers["Content-Length"] = length
    return RelayResponse(resources, limit_bytes, media_type, headers)


async def forward(
    request, method, url, headers, *, limit_mib, map_error,
    client=None, create_client=None, extensions=None, open_stream=None, log_upload=False,
):
    user = request.state.limit_user
    resources = _RelayResources(user, await _take_slot(request, user))
    body_error = None

    async def upload():
        nonlocal body_error
        received = 0
        try:
            async for chunk in request.stream():
                received += len(chunk)
                if chunk:
                    yield chunk
        except Exception as exc:
            body_error = exc
            raise
        if log_upload:
            logger.info("Received %d bytes of data", received)

    try:
        try:
            if client is None:
                client = create_client()
                resources.own_client(client)

            outbound_headers = httpx.Headers(headers)
            outbound_headers["Accept-Encoding"] = "identity"
            content = None
            if method in ("POST", "PATCH"):
                length = request.headers.get("content-length")
                if length is not None:
                    outbound_headers["Content-Length"] = length
                    content = upload()
                elif _is_chunked(request):
                    content = upload()
                else:
                    # httpx adds "Content-Length: 0", as the buffered relay did.
                    content = b""
                    if log_upload:
                        logger.info("Received 0 bytes of data")

            options = {"headers": outbound_headers, "extensions": extensions, "content": content}
            if open_stream is None:
                outgoing = client.build_request(method, url, **options)
                upstream = await client.send(outgoing, stream=True)
            else:
                upstream = await open_stream(client, method, url, **options)
            resources.own_upstream(upstream)
        except HTTPException:
            raise
        except Exception as exc:
            if body_error is not None:
                if exc is body_error:
                    raise
                raise body_error from None
            raise map_error(exc) from exc

        if log_upload:
            logger.info("[eLabFTW] Response: %d", upstream.status_code)
        return _reply(resources, limit_mib)
    except BaseException:
        await resources.close()
        raise
