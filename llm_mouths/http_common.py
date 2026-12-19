"""Interrupt a urllib response read by shutting down its underlying socket."""
import http.client
import socket
import os
import json
import queue
import threading
import time
import urllib.error
import urllib.request
from contextlib import closing

from . import codes
from .base import Backend, Chunk
from .redaction import scrub


class SocketBag:
    """The sockets one request has opened, so cancel and the deadline can close them while the request still waits
    for connection, upload or response headers (before the response object exists)."""

    def __init__(self):
        self._lock = threading.Lock()
        self._sockets = []
        self._closed = False

    def add(self, sock):
        with self._lock:
            if not self._closed:
                self._sockets.append(sock)
                return
        self._shutdown(sock)

    def close_all(self):
        with self._lock:
            self._closed = True
            sockets, self._sockets = self._sockets, []
        for sock in sockets:
            self._shutdown(sock)

    @staticmethod
    def _shutdown(sock):
        # Only the TCP connection is cut, and only through the plain socket's own method: the thread that reads owns the
        # TLS layer and the file descriptor and closes them. (SSLSocket.shutdown and close, called from another thread,
        # would change the TLS state or free a descriptor that is in use.)
        try:
            socket.socket.shutdown(sock, socket.SHUT_RDWR)
        except (OSError, ValueError, TypeError):
            pass


_current_request = threading.local()


def _track(sock):
    bag = getattr(_current_request, "bag", None)
    if bag is not None and sock is not None:
        bag.add(sock)
    return sock


class _TrackedMixin:
    """Registers each socket of the connection with the request that is being made by this thread."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        create = self._create_connection
        self._create_connection = lambda *a, **k: _track(create(*a, **k))

    def connect(self):
        super().connect()
        _track(self.sock)


class TrackedHTTPConnection(_TrackedMixin, http.client.HTTPConnection):
    pass


class TrackedHTTPSConnection(_TrackedMixin, http.client.HTTPSConnection):
    pass


class TrackedHTTPHandler(urllib.request.HTTPHandler):
    def http_open(self, req):
        return self.do_open(TrackedHTTPConnection, req)


class TrackedHTTPSHandler(urllib.request.HTTPSHandler):
    def https_open(self, req):
        return self.do_open(TrackedHTTPSConnection, req, context=getattr(self, "_context", None))


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """Never follow a redirect: the answer is the HTTP error (for example http_302)."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def no_redirect_opener(context=None, direct=False):
    """An opener like urllib's default one, except that it does not follow redirects.

    A mouth sends its requests, and the API key in them, to the configured base_url only. Following a
    redirect could send them to another host, or from https to plain http, or into an internal network.
    """
    handlers = [NoRedirect(), TrackedHTTPHandler(), TrackedHTTPSHandler(context=context)]
    if direct:
        # An empty proxy table: the environment's proxy settings are not used for this opener.
        handlers.append(urllib.request.ProxyHandler({}))
    return urllib.request.build_opener(*handlers)


def configured_opener(cfg, opener=None, base_url=None):
    """Injected transports own TLS; otherwise use this mouth's validated bundle. No redirects are followed.

    A mouth at a loopback address (the local Ollama, for example) never goes through the proxy named in the
    environment: its conversation must stay on the machine, and `external` is false for it.
    """
    if opener is not None:
        return opener
    from .base import is_loopback
    from .config import ca_context
    built = no_redirect_opener(ca_context(cfg), direct=bool(base_url) and is_loopback(base_url))

    def open_without_redirects(request, *, timeout):
        return built.open(request, timeout=timeout)

    return open_without_redirects


def shutdown_response(response):
    """Cut the TCP connection under a response from another thread (see SocketBag): nothing is closed here; the
    thread that reads gets an end or an error and closes the response itself."""
    pending, seen = [response], set()
    while pending:
        item = pending.pop()
        if id(item) in seen:
            continue
        seen.add(id(item))
        if isinstance(item, socket.socket):
            SocketBag._shutdown(item)
        else:
            for name in ("fp", "raw", "_sock"):
                value = getattr(item, name, None)
                if value is not None:
                    pending.append(value)


def close_response(response):
    """Shutdown first: HTTPResponse.close alone can wait on a blocked reader.

    urllib responses expose the socket through fp.raw._sock (with another fp
    wrapper for some handlers). Fake openers without a socket only need close.
    """
    pending, seen = [response], set()
    while pending:
        item = pending.pop()
        if id(item) in seen:
            continue
        seen.add(id(item))
        if isinstance(item, socket.socket):
            try:
                item.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                item.close()
            except OSError:
                pass
        else:
            for name in ("fp", "raw", "_sock"):
                value = getattr(item, name, None)
                if value is not None:
                    pending.append(value)
    response.close()


class TransportError(Exception):
    def __init__(self, chunk):
        self.chunk = chunk
        super().__init__(chunk.code)


# Wire-byte limits, shared by every HTTP mouth.
MAX_LINE_BYTES = 1024 * 1024
MAX_EVENT_BYTES = 1024 * 1024
MAX_RESPONSE_BYTES = 64 * 1024 * 1024
# Probes read small documents: the list of Ollama models and its version.
MAX_TAGS_BYTES = 2 * 1024 * 1024
MAX_VERSION_BYTES = 64 * 1024


def too_large(limit):
    return TransportError(Chunk('error', code=codes.RESPONSE_TOO_LARGE,
                                meta={'args': {'limit': limit}}))


def bounded_response_lines(response, max_bytes=None):
    """Use sized reads on real responses; injected iterable lines are checked too."""
    max_bytes = MAX_RESPONSE_BYTES if max_bytes is None else max_bytes
    total = 0
    reader = getattr(response, 'readline', None)
    def sized_lines():
        while True:
            raw = reader(MAX_LINE_BYTES + 1)
            if not raw:
                return
            yield raw

    source = sized_lines() if callable(reader) else iter(response)
    for raw in source:
        size = len(raw.encode('utf-8') if isinstance(raw, str) else raw)
        total += size
        if size > MAX_LINE_BYTES:
            raise too_large(MAX_LINE_BYTES)
        if total > max_bytes:
            raise too_large(max_bytes)
        yield raw


def response_json(opener, request, timeout, max_bytes=None):
    """Read a bounded JSON document using the same deadline as streamed HTTP."""
    from .base import Cancel
    lines = response_lines(opener, request, timeout, Cancel(), max_bytes=max_bytes)
    with closing(lines):
        return json.loads(b"".join(raw.encode("utf-8") if isinstance(raw, str) else raw
                                   for raw in lines))


def response_lines(opener, request, timeout, cancel, *, secrets=(), max_bytes=None):
    """Bound opening and reading by one deadline, including a silent peer.

    The reader owns the response; shutdown interrupts socket reads. A late
    opener result is closed even after the caller has timed out or cancelled.
    """
    deadline = time.monotonic() + timeout
    inbox = queue.Queue(maxsize=8)
    stopped = threading.Event()
    lock = threading.Lock()
    resource = []
    sockets = SocketBag()

    def stop():
        stopped.set()
        sockets.close_all()
        with lock:
            owned = list(resource)
        for response in owned:
            try:
                shutdown_response(response)
            except Exception:
                pass

    def send(kind, value=None):
        while not stopped.is_set():
            try:
                inbox.put((kind, value), timeout=0.02)
                return
            except queue.Full:
                pass

    def read():
        response = None
        phase = codes.UNREACHABLE
        _current_request.bag = sockets
        try:
            try:
                response = opener(request, timeout=timeout)
            except urllib.error.HTTPError as exc:
                response = exc
            with lock:
                resource.append(response)
            if stopped.is_set():
                return
            phase = codes.READ_FAILED
            if isinstance(response, urllib.error.HTTPError):
                try:
                    detail_bytes = response.read(MAX_LINE_BYTES + 1)
                    if len(detail_bytes) > MAX_LINE_BYTES:
                        raise too_large(MAX_LINE_BYTES)
                    detail = detail_bytes.decode('utf-8', 'replace')
                except TransportError:
                    raise
                except Exception:
                    detail = ''
                # Extract the plain message before redacting and shortening it.
                try:
                    detail = json.loads(detail).get('error', detail)
                    if isinstance(detail, dict):
                        detail = detail.get('message', '')
                except (ValueError, AttributeError):
                    pass
                status = response.code
                code = (codes.API_KEY_REJECTED if status in (401, 403) else
                        codes.QUOTA_EXCEEDED if status == 429 else codes.http_error(status))
                send('error', Chunk('error', code=code, meta={'args': {}, 'detail': scrub(str(detail), secrets=secrets)[:300]}))
                return
            for raw in bounded_response_lines(response, max_bytes):
                if stopped.is_set():
                    return
                send('line', raw)
            send('eof')
        except TransportError as exc:
            send('error', exc.chunk)
        except Exception as exc:
            send('error', Chunk('error', code=phase, meta={'args': {}, 'detail': scrub(request.full_url + ': ' + str(exc), secrets=secrets)[:300]}))
        finally:
            _current_request.bag = None
            if response is not None:
                try:
                    close_response(response)
                except Exception:
                    pass
            with lock:
                resource.clear()

    cancel.register(stop)
    worker = threading.Thread(target=read, daemon=True, name='llm-http-reader')
    if not cancel.is_set():
        worker.start()
    try:
        while not cancel.is_set():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TransportError(Chunk('error', code=codes.TIMEOUT, meta={'args': {}}))
            try:
                kind, value = inbox.get(timeout=min(remaining, 0.02))
            except queue.Empty:
                continue
            if kind == 'eof':
                return
            if kind == 'error':
                raise TransportError(value)
            yield value
    finally:
        stop()
        cancel.unregister(stop)
        # The reading thread closes the response itself once the connection is cut; give it a moment to do so.
        if worker.is_alive() and worker is not threading.current_thread():
            worker.join(0.2)


def sse_payloads(lines):
    """Decode data events; multiline SSE requires a blank separator.

    Single-line JSON events are also accepted without a blank separator, as used
    by existing injected openers.
    """
    data = []
    event_bytes = 0
    for raw in lines:
        event_bytes += len(raw.encode('utf-8') if isinstance(raw, str) else raw)
        if event_bytes > MAX_EVENT_BYTES:
            raise too_large(MAX_EVENT_BYTES)
        line = (raw if isinstance(raw, str) else raw.decode('utf-8', 'replace')).rstrip('\r\n')
        if not line:
            if data:
                yield '\n'.join(data)
                data = []
            event_bytes = 0
        elif line.startswith('data:'):
            data.append(line[5:].lstrip(' '))
            # Only try the first line. Never rejoin/reparse a growing event.
            if len(data) == 1:
                try:
                    json.loads(data[0])
                    complete = True
                except ValueError:
                    complete = data[0] == '[DONE]'
                if complete:
                    yield data[0]
                    data = []
                    event_bytes = 0


class APIBackend(Backend):
    kind = 'api'
    external = True

    def __init__(self, id, label, cfg, opener=None):
        super().__init__(id, label, cfg)
        self.base_url = cfg.get('base_url', self.default_url).rstrip('/')
        self.key_env = cfg.get('api_key_env', self.default_key_env)
        self.opener = configured_opener(cfg, opener, self.base_url)

    def models(self):
        return super().models()

    def _checked(self):
        reason = self.availability()
        return reason is None, '', ''

    def _stream(self, req, cancel, mi):
        reason = self.availability()
        if reason:
            yield Chunk('error', code=reason['code'], meta={'args': reason['args']})
            return
        key = self.api_key()
        try:
            url, body, headers = self.prepare(req, key)
            from .base import http_rules_delivered
            if not http_rules_delivered(req, self.mouth_kind, body, self.rules_placement):
                yield Chunk('error', code=codes.RULES_NOT_DELIVERED)
                return
            http = urllib.request.Request(url, data=json.dumps(body).encode('utf-8'),
                                          method='POST', headers={'Content-Type': 'application/json', **headers})
        except Exception:
            yield Chunk('error', code=codes.UNREACHABLE, meta={'args': {}})
            return
        lines = response_lines(self.opener, http, self.request_timeout(req), cancel,
                               secrets=(key, *self._diagnostic_secrets()))
        try:
            with closing(lines):
                for chunk in self.parse(sse_payloads(lines), req, mi, key):
                    if cancel.is_set():
                        return
                    yield chunk
        except TransportError as exc:
            if not cancel.is_set():
                yield exc.chunk
        except (ValueError, TypeError, KeyError, AttributeError, IndexError, RecursionError):
            if not cancel.is_set():
                yield Chunk('error', code=codes.BAD_RESPONSE, meta={'args': {}})

    def provider_error(self, value, key):
        if isinstance(value, dict):
            value = value.get('message', '')
        if not isinstance(value, str):
            value = ''
        return Chunk('error', code=codes.BACKEND_ERROR,
                     meta={'args': {}, 'detail': scrub(str(value), secrets=(key, *self._diagnostic_secrets()))[:300]})
