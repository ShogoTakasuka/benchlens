"""Apply request size and idle limits at the ASGI boundary."""

import asyncio
import json
import logging
import time
from collections import deque
from contextlib import asynccontextmanager
from dataclasses import dataclass
from threading import Lock

from fastapi import HTTPException

MIB = 1024 * 1024
OTHER_BODY_LIMIT = 64 * 1024
LLM_BODY_LIMIT = 32 * MIB
LLM_BODY_ELEMENT_LIMIT = 300_000
LLM_BODY_SECONDS = 300.0
RECEIVE_IDLE_SECONDS = 60.0
SEND_IDLE_SECONDS = 60.0
SEND_SLICE_BYTES = 64 * 1024
DB_SESSION_CONCURRENCY = 16
DB_SESSION_WAITERS = 1_000
DB_SESSION_WAIT_SECONDS = 10.0

logger = logging.getLogger(__name__)
_now = time.monotonic
_limit_counts = {}
_limit_lock = Lock()


class ByteBudget:
    """Track the bytes held by concurrent requests."""

    def __init__(self, limit: int):
        self.limit = limit
        self.used = 0
        self._lock = Lock()

    def try_add(self, n: int) -> bool:
        with self._lock:
            if self.used + n > self.limit:
                return False
            self.used += n
            return True

    def sub(self, n: int) -> None:
        with self._lock:
            self.used -= n


class SlotFull(Exception):
    """The caller cannot join the slot queue."""


class SlotToken:
    def __init__(self, gate, user):
        self._gate = gate
        self._user = user
        self._released = False
        self.handed_over = False

    def release(self):
        self._gate._release(self)


@dataclass(eq=False)
class _SlotWaiter:
    user: str | None
    loop: asyncio.AbstractEventLoop
    future: asyncio.Future
    token: SlotToken | None = None


class SlotGate:
    """Limit concurrent work across threads and event loops."""

    def __init__(self, total=None, per_user=None, max_waiting=None):
        self._total = total
        self._per_user = per_user
        self._max_waiting = max_waiting
        self._held = 0
        self._held_by_user = {}
        self._waiting = deque()
        self._lock = Lock()

    def _available(self, user):
        return (self._total is None or self._held < self._total) and (
            user is None
            or self._per_user is None
            or self._held_by_user.get(user, 0) < self._per_user
        )

    def _take(self, user):
        self._held += 1
        if user is not None:
            self._held_by_user[user] = self._held_by_user.get(user, 0) + 1
        return SlotToken(self, user)

    def _return(self, token):
        token._released = True
        self._held -= 1
        user = token._user
        if user is not None:
            self._held_by_user[user] -= 1
            if self._held_by_user[user] == 0:
                del self._held_by_user[user]

    async def acquire(self, user):
        loop = asyncio.get_running_loop()
        with self._lock:
            if self._available(user):
                return self._take(user)
            if self._max_waiting is not None:
                waiting = sum(waiter.user == user for waiter in self._waiting)
                if waiting >= self._max_waiting:
                    raise SlotFull
            waiter = _SlotWaiter(user, loop, loop.create_future())
            self._waiting.append(waiter)

        try:
            return await waiter.future
        except asyncio.CancelledError:
            with self._lock:
                token = waiter.token
                if token is None:
                    self._waiting.remove(waiter)
            if token is not None:
                token.release()
            raise

    @staticmethod
    def _deliver(future, token):
        # Cancellation can reach the Future before the loop delivers the grant.
        if not future.done():
            future.set_result(token)

    def _release(self, token):
        with self._lock:
            if token._released:
                return
            self._return(token)
            while self._waiting:
                waiter = next(
                    (item for item in self._waiting if self._available(item.user)), None
                )
                if waiter is None:
                    return
                self._waiting.remove(waiter)
                grant = self._take(waiter.user)
                waiter.token = grant
                try:
                    waiter.loop.call_soon_threadsafe(self._deliver, waiter.future, grant)
                except RuntimeError:
                    # A closed loop cannot receive the grant.
                    self._return(grant)
                    continue
                return

    def counts(self):
        with self._lock:
            users = self._held_by_user.keys() | {
                waiter.user for waiter in self._waiting if waiter.user is not None
            }
            return {"held": self._held, "waiting": len(self._waiting), "users": len(users)}


def note_limit(name, user=None):
    with _limit_lock:
        now = _now()
        last, count = _limit_counts.get(name, (now - 60.0, 0))
        count += 1
        if now - last < 60.0:
            _limit_counts[name] = (last, count)
            return
        _limit_counts[name] = (now, 0)
        logger.warning("limit hit: name=%s count=%d user=%s", name, count, user[:8] if user else "-")


def limit_error(kind, status, limit):
    if status == 408:
        if kind == "llm":
            return "The request timed out. Please try again.", "timeout", {}
        return (
            "The upload stopped partway. Check your connection and send it again.",
            "upload_stalled",
            {},
        )
    if kind == "relay":
        limit_mib = limit // MIB
        return (
            f"The file is too large (limit {limit_mib} MiB). Make it smaller and send it again.",
            "upload_too_large",
            {"limit_mib": limit_mib},
        )
    if kind == "llm":
        return "LLM input is too large", "context_too_large", {}
    return "The request is too large.", "request_too_large", {}


class CodedHTTPError(HTTPException):
    limit_name = None

    def __init__(self, status_code, detail, code, args, headers=None, limit_name=None):
        super().__init__(status_code=status_code, detail=detail, headers=headers)
        self.code = code
        self.args_ = args
        if limit_name is not None:
            self.limit_name = limit_name


def _db_busy():
    return CodedHTTPError(
        503, "BenchLens is busy right now. Please wait a moment and try again.",
        "db_busy", {}, headers={"Retry-After": "5"}, limit_name="db_busy",
    )


class DatabaseSessionLimit:
    """Limit database sessions on one event loop."""

    def __init__(self):
        self._slots = asyncio.Semaphore(DB_SESSION_CONCURRENCY)
        self._waiting = 0

    @asynccontextmanager
    async def slot(self, *, continuation):
        if not self._slots.locked():
            await self._slots.acquire()
        else:
            if not continuation and self._waiting >= DB_SESSION_WAITERS:
                raise _db_busy()
            self._waiting += 1
            try:
                # Acquire in this task so cancellation cannot lose a grant
                # between a child task taking the slot and this task resuming.
                async with asyncio.timeout(None if continuation else DB_SESSION_WAIT_SECONDS):
                    await self._slots.acquire()
            except TimeoutError:
                raise _db_busy() from None
            finally:
                self._waiting -= 1
        try:
            yield
        finally:
            self._slots.release()


class BodyTooLarge(CodedHTTPError):
    limit_name = "body_too_large"

    def __init__(self, kind, limit):
        super().__init__(413, *limit_error(kind, 413, limit))
        self.kind = kind
        self.limit = limit


class BodyStalled(CodedHTTPError):
    limit_name = "body_stalled"

    def __init__(self, kind, limit):
        super().__init__(408, *limit_error(kind, 408, limit))
        self.kind = kind
        self.limit = limit


class AmbiguousLength(CodedHTTPError):
    limit_name = "ambiguous_length"

    def __init__(self):
        super().__init__(
            400, "The request is not valid.", "ambiguous_length", {},
        )


def error_body(exc):
    return {"detail": exc.detail, "code": exc.code, "args": exc.args_}


class BodyLimitMiddleware:
    """Count request bytes and apply idle limits outside the HTTP middleware."""

    def __init__(self, app, relay_limit):
        self.app = app
        self.relay_limit = relay_limit

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        path = scope["path"]
        if path.startswith(("/api/proxy/", "/api/elabftw/")):
            kind, limit = "relay", self.relay_limit
        elif path in ("/api/llm/ask", "/api/llm/extract"):
            kind, limit = "llm", LLM_BODY_LIMIT
        else:
            kind, limit = "other", OTHER_BODY_LIMIT

        headers = dict(scope["headers"])
        content_length = headers.get(b"content-length")
        received = 0
        started = False
        tripped = False
        body_done = content_length is None and b"transfer-encoding" not in headers
        cut = False

        async def counted_receive():
            nonlocal received, tripped, body_done, cut
            if cut:
                return {"type": "http.disconnect"}
            # Error responses and completed requests can wait for disconnect.
            if tripped or body_done:
                return await receive()
            if started:
                message = await receive()
            else:
                try:
                    async with asyncio.timeout(RECEIVE_IDLE_SECONDS):
                        message = await receive()
                except TimeoutError:
                    tripped = True
                    raise BodyStalled(kind, limit) from None

            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    if started:
                        cut = True
                        note_limit("body_too_large", scope.get("state", {}).get("limit_user"))
                        return {"type": "http.disconnect"}
                    tripped = True
                    raise BodyTooLarge(kind, limit)
                body_done = not message.get("more_body")
            return message

        async def guarded_send(message):
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            if message["type"] != "http.response.body":
                await send(message)
                return

            body = message.get("body", b"")
            slice_bytes = SEND_SLICE_BYTES
            try:
                if len(body) <= slice_bytes:
                    async with asyncio.timeout(SEND_IDLE_SECONDS):
                        await send(message)
                    return
                view = memoryview(body)
                for start in range(0, len(view), slice_bytes):
                    end = start + slice_bytes
                    piece = {
                        **message,
                        "body": view[start:end],
                        "more_body": end < len(view) or message.get("more_body", False),
                    }
                    async with asyncio.timeout(SEND_IDLE_SECONDS):
                        await send(piece)
            except TimeoutError:
                note_limit("send_stalled", scope.get("state", {}).get("limit_user"))
                raise

        # RFC 9112 6.3: Content-Length together with Transfer-Encoding is refused
        # without reading the body, and the connection is closed. Every header
        # line is checked so that a repeated name cannot hide one of them.
        names = {name.lower() for name, _ in scope["headers"]}
        if b"content-length" in names and b"transfer-encoding" in names:
            note_limit("ambiguous_length")
            body = json.dumps(error_body(AmbiguousLength())).encode("utf-8")
            await guarded_send({
                "type": "http.response.start",
                "status": 400,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode("ascii")),
                    (b"connection", b"close"),
                    (b"x-content-type-options", b"nosniff"),
                ],
            })
            await guarded_send({"type": "http.response.body", "body": body})
            return

        if content_length is not None:
            try:
                length = int(content_length) if content_length.isdigit() else -1
            except ValueError:
                length = -1
            if length < 0 or length > limit:
                note_limit("body_too_large")
                body = json.dumps(error_body(BodyTooLarge(kind, limit))).encode("utf-8")
                await guarded_send({
                    "type": "http.response.start",
                    "status": 413,
                    "headers": [
                        (b"content-type", b"application/json"),
                        (b"content-length", str(len(body)).encode("ascii")),
                        (b"x-content-type-options", b"nosniff"),
                    ],
                })
                await guarded_send({"type": "http.response.body", "body": body})
                return

        await self.app(scope, counted_receive, guarded_send)
