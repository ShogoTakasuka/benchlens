"""Per-user app login, terminal instructions, and local status checks."""
import os
import calendar
import math
import selectors
import sys
from pathlib import Path
import re
import shlex
import signal
import shutil
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass, field

from . import codes
from .config import ConfigError, validate_config, validate_id
from .cli_common import child_env, resolve_executable, retired_executable_reason


CLAUDE_LOGIN_TIMEOUT = 600
CLAUDE_FINISH_WAIT = 60
CHATGPT_LOGIN_TIMEOUT = 900
LOGIN_URL_TIMEOUT = 30
LOGIN_CLEANUP_TIMEOUT = 1
LOGIN_STATUS_CHECK_TIMEOUT = 5
LOGOUT_TIMEOUT = 10
MAX_LOGIN_LINE_BYTES = 1024 * 1024
MAX_LOGIN_BYTES = 64 * 1024 * 1024
_GROUP_PS_TIMEOUT = 2
_MAX_GROUP_PS_BYTES = 1024 * 1024

CODEX_AUTH_ARGS = ("-c", 'cli_auth_credentials_store="file"')


class LoginError(Exception):
    """Only a stable identifier; no authentication material or child output."""

    def __init__(self, code, args_=None):
        self.code, self.args_ = code, dict(args_ or {})
        super().__init__(code)


@dataclass(repr=False)
class LoginStart:
    handle: object
    url: str = field(repr=False)
    code: str | None = field(default=None, repr=False)

    def __repr__(self):
        return "<LoginStart>"


_active = {}
_active_lock = threading.RLock()
_ansi = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07]*(?:\x07|\x1b\\)")   # the reference form; _strip_ansi gives the same result
_csi_or_osc = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\]")


def _strip_ansi(text):
    """Remove terminal escape sequences; same result as _ansi.sub("", text) in time linear in len(text).

    The regular expression gave a start of "ESC ]" without an end the whole rest of the text to scan again,
    so many such starts took quadratic time. The end of such a sequence is the first BEL after it, or, with
    no BEL left, the last "ESC \\" (what the pattern's backtracking found); both are located once.
    """
    if "\x1b" not in text:
        return text
    last_bel, last_st = text.rfind("\x07"), text.rfind("\x1b\\")
    out, pos, search = [], 0, 0
    while True:
        match = _csi_or_osc.search(text, search)
        if match is None:
            break
        end = match.end()
        if match.group() == "\x1b]":
            if last_bel >= end:
                end = text.find("\x07", end) + 1
            elif last_st >= end:
                end = last_st + 2
            else:
                search = end
                continue
        out.append(text[pos:match.start()])
        pos = search = end
    out.append(text[pos:])
    return "".join(out)


def _stop_process(proc):
    # Also stop grandchildren after the direct child has exited.
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except OSError:
        pass
    try:
        proc.wait(timeout=LOGIN_CLEANUP_TIMEOUT)
    except subprocess.TimeoutExpired:
        pass


def _list_group_members(pgid):
    """Return (pid, start epoch) from bounded, locale-independent POSIX ps."""
    proc = None
    try:
        deadline = time.monotonic() + _GROUP_PS_TIMEOUT
        proc = subprocess.Popen(
            ["ps", "-axo", "pid=,pgid=,lstart="], env={"PATH": os.defpath, "LC_ALL": "C", "TZ": "UTC0"},
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        data = bytearray()
        os.set_blocking(proc.stdout.fileno(), False)
        with selectors.DefaultSelector() as selector:
            selector.register(proc.stdout, selectors.EVENT_READ)
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0 or not selector.select(remaining):
                    return None
                chunk = os.read(proc.stdout.fileno(), min(8192, _MAX_GROUP_PS_BYTES + 1 - len(data)))
                if not chunk:
                    break
                data.extend(chunk)
                if len(data) > _MAX_GROUP_PS_BYTES:
                    return None
        if proc.wait(timeout=max(0, deadline - time.monotonic())) != 0:
            return None
        members = []
        for line in data.decode("ascii").splitlines():
            pid, group, started = line.split(None, 2)
            pid, group = int(pid), int(group)
            if group == pgid:
                epoch = calendar.timegm(time.strptime(started.strip(), "%a %b %d %H:%M:%S %Y"))
                members.append((pid, epoch))
        return members
    except (OSError, ValueError, OverflowError, UnicodeError, subprocess.SubprocessError):
        return None
    finally:
        if proc is not None:
            # Only the ps child, never a remembered login PID.
            try:
                if proc.returncode is None:
                    proc.kill()
                proc.wait(timeout=max(0, deadline - time.monotonic()))
            except (OSError, subprocess.TimeoutExpired):
                # Popen retains an unreaped child for a later nonblocking reap.
                pass
            finally:
                proc.stdout.close()


def stop_children(handle):
    """Stop owned children; return stopped, gone, or unverified without guessing PIDs."""
    if not isinstance(handle, _Handle):
        return "unverified"
    stopped = unverified = False
    with handle._lock:
        for proc, started, observed in handle._children.values():
            # Do not poll here: an unreaped child pins its PID, even as a zombie.
            if proc.returncode is None:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                    stopped = True
                except ProcessLookupError:
                    pass
                except OSError:
                    unverified = True
                try:
                    proc.wait(timeout=LOGIN_CLEANUP_TIMEOUT)
                except subprocess.TimeoutExpired:
                    unverified = True
                handle._observe_exit(proc)
                continue
            members = _list_group_members(proc.pid)
            if members is None:
                unverified = True
                continue
            for pid, epoch in members:
                if (started is None or observed is None
                        or not math.floor(started) <= epoch < math.floor(observed)):
                    unverified = True
                    continue
                try:
                    os.kill(pid, signal.SIGKILL)
                    stopped = True
                except ProcessLookupError:
                    pass
                except OSError:
                    unverified = True
    return "unverified" if unverified else "stopped" if stopped else "gone"


_whitespace = re.compile(r"\s")
_URL_PREFIX = "https://"


def _find_url(text, eof):
    """The first "https://" followed by non-space characters and a space (or the end, with eof).

    The same result as re.search(r"https://\\S+(?=\\s)" or r"...(?=\\s|$)"), but each run of non-space
    characters is measured once instead of once per "https://" inside it.
    """
    start, run_end = text.find(_URL_PREFIX), -1
    while start >= 0:
        if start >= run_end:
            space = _whitespace.search(text, start)
            run_end = space.start() if space else len(text)
            ended = space is not None or eof
        if ended and run_end > start + len(_URL_PREFIX):
            return start, run_end
        start = text.find(_URL_PREFIX, start + 1)
    return None


def _display(text, kind, *, eof=False):
    text = _strip_ansi(text)
    found = _find_url(text, eof)
    if found is None:
        return None
    url = text[found[0]:found[1]]
    if kind == "claude":
        return url, None
    suffix = r"(?=\s|$)" if eof else r"(?=\s)"
    code = re.search(r"(?m)^[ \t]*([A-Za-z0-9]{4}-[A-Za-z0-9]{5})" + suffix, text[found[1]:])
    return (url, code.group(1)) if code else None


class _Handle:
    """Process-local opaque capability. Never retain the displayed credentials."""

    def __init__(self, config, user, mouth):
        self.user, self.mouth_id, self.kind = user, mouth["id"], mouth["kind"]
        self.started = time.monotonic()
        self.deadline = self.started + (CLAUDE_LOGIN_TIMEOUT if self.kind == "claude" else CHATGPT_LOGIN_TIMEOUT)
        self._config = config
        self._key = (user, self.mouth_id)
        self._lock = threading.RLock()
        self._ready = threading.Condition(self._lock)
        self._stop = threading.Event()
        self._exited = threading.Event()
        self._display = None
        self._error = None
        self._closed = self._finishing = self._disposed = False
        self._terminal = None
        self._code_sent = self._recovering = False
        self._child_outcome = None
        self.proc = self._tmp = self._timer = self._reader = None
        self._status_proc = None
        self._children = {}

    def __repr__(self):
        return "<LoginHandle>"

    def _remember_child(self, proc):
        self._children[id(proc)] = [proc, time.time(), None]

    def _observe_exit(self, proc=None):
        """Record the first exit observation, including after a blocking wait."""
        with self._lock:
            proc = self.proc if proc is None else proc
            returncode = proc.poll()
            child = self._children.get(id(proc))
            if returncode is not None and child is not None and child[2] is None:
                child[2] = time.time()
            return returncode

    def _dispose(self):
        forget_status(self._config, self.user, self.mouth_id)      # the login process has ended: the status may have changed
        with self._lock:
            if self._disposed:
                return
            self._disposed = True
            if self.proc is not None:
                _stop_process(self.proc)
                self._observe_exit(self.proc)
                for pipe in (self.proc.stdin, self.proc.stdout):
                    if pipe is not None:
                        pipe.close()
            if self._tmp is not None:
                self._tmp.cleanup()
            self._exited.set()
            self._ready.notify_all()

    def _close(self, error=None, *, status=None):
        forget_status(self._config, self.user, self.mouth_id)
        with self._lock:
            if self._closed:
                return
            self._closed, self._error, self._display = True, error, None
            self._terminal = (status or ("failed" if error else "cancelled"), error)
            self._stop.set()
            if self._timer is not None:
                self._timer.cancel()
            if self._status_proc is not None:
                _stop_process(self._status_proc)
                self._observe_exit(self._status_proc)
                self._status_proc = None
            self._dispose()
            self._ready.notify_all()
        with _active_lock:
            if _active.get(self._key) is self:
                del _active[self._key]

    def _watch(self):
        text = ""
        found = False
        total = line_bytes = 0
        try:
            while not self._stop.is_set():
                with self._lock:
                    if self._disposed:
                        break
                    try:
                        raw = os.read(self.proc.stdout.fileno(), 8192)
                    except BlockingIOError:
                        raw = None
                    ended = self._observe_exit() is not None
                    if not found and raw:
                        total += len(raw)
                        for part in raw.splitlines(keepends=True):
                            line_bytes += len(part)
                            if line_bytes > MAX_LOGIN_LINE_BYTES or total > MAX_LOGIN_BYTES:
                                self._error = codes.LOGIN_FAILED
                                self._dispose()
                                return
                            if part.endswith(b"\n"):
                                line_bytes = 0
                        text += raw.decode("utf-8", "replace")
                    if not found:
                        display = _display(text, self.kind, eof=raw == b"")
                        if not display and self.kind == "chatgpt" and "Continue only if you started this login in Codex." in _strip_ansi(text):
                            self._error = codes.LOGIN_URL_NOT_FOUND
                            self._dispose()
                            return
                        if display:
                            self._display = display
                            text, found = "", True
                            self._ready.notify_all()
                    if raw == b"" or (ended and (found or raw is None)):
                        if not found:
                            self._error = codes.LOGIN_URL_NOT_FOUND
                        self._dispose()
                        break
                self._stop.wait(0.01)
        except (OSError, ValueError):
            with self._lock:
                if not self._closed:
                    self._error = codes.LOGIN_FAILED
                    self._dispose()


def start(config, user, mouth_id):
    """Start login and return LoginStart(handle, url, code). No shell or host login."""
    try:
        config, mouth = _mouth(config, mouth_id)
        validate_user(user)
        home = location(config, user, mouth_id)
        exe = resolve_executable(mouth, "claude" if mouth["kind"] == "claude" else "codex", mouth.get("search_paths", ()))
        if retired_executable_reason(mouth.get("executable")) or retired_executable_reason(exe):
            raise LoginError(codes.RETIRED_KIND)
        if not exe:
            raise LoginError(codes.BACKEND_UNAVAILABLE)
        handle = _Handle(config, user, mouth)
        forget_status(config, user, mouth_id)
        with _active_lock:
            if handle._key in _active:
                raise LoginError(codes.LOGIN_IN_PROGRESS)
            _active[handle._key] = handle
    except ConfigError as exc:
        raise LoginError(exc.code, exc.args_) from None
    try:
        with handle._lock:
            if handle._closed:
                raise LoginError(handle._error or codes.LOGIN_HANDLE_CLOSED)
            home = location(config, user, mouth_id, create=True)
            env = environment(mouth["kind"], home)
            if mouth["kind"] == "claude":
                env["BROWSER"] = "true"
            from .cli_common import PrivateTemp
            try:
                handle._tmp = PrivateTemp("llm-mouths-login-", env)
            except OSError:
                raise LoginError(codes.LOGIN_FAILED) from None
            handle.started = time.monotonic()
            handle.deadline = handle.started + (CLAUDE_LOGIN_TIMEOUT if handle.kind == "claude" else CHATGPT_LOGIN_TIMEOUT)
            handle.proc = subprocess.Popen(
                [exe, *(["auth", "login"] if handle.kind == "claude" else ["login", "--device-auth", *CODEX_AUTH_ARGS])],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                bufsize=0, env=env, cwd=handle._tmp.name, start_new_session=True)
            handle._remember_child(handle.proc)
            os.set_blocking(handle.proc.stdout.fileno(), False)
            os.set_blocking(handle.proc.stdin.fileno(), False)
            handle._timer = threading.Timer(max(0, handle.deadline - time.monotonic()),
                                            lambda: _expire(handle))
            handle._timer.daemon = True
            handle._timer.start()
            handle._reader = threading.Thread(target=handle._watch, daemon=True)
            handle._reader.start()
        url_deadline = min(handle.deadline, handle.started + LOGIN_URL_TIMEOUT)
        with handle._ready:
            while not handle._display and not handle._error and not handle._closed:
                remaining = url_deadline - time.monotonic()
                if remaining <= 0:
                    raise LoginError(codes.LOGIN_TIMEOUT)
                handle._ready.wait(remaining)
            if handle._error or handle._closed:
                raise LoginError(handle._error or codes.LOGIN_HANDLE_CLOSED)
            url, code = handle._display
            handle._display = None
            return LoginStart(handle, url, code)
    except ConfigError as exc:
        handle._close()
        raise LoginError(exc.code, exc.args_) from None
    except LoginError:
        handle._close()
        raise
    except Exception:
        handle._close()
        raise LoginError(codes.SPAWN_FAILED) from None


# A Claude login code is a short line; a long one only holds a finish slot while it is sent.
MAX_LOGIN_CODE_BYTES = 4096


def login_code_acceptable(code):
    """A non-empty, single-line string of at most MAX_LOGIN_CODE_BYTES bytes (UTF-8)."""
    return (isinstance(code, str) and 0 < len(code) <= MAX_LOGIN_CODE_BYTES and "\n" not in code and "\r" not in code
            and len(code.encode("utf-8")) <= MAX_LOGIN_CODE_BYTES)


def finish(handle, code=None, *, user):
    """Complete the starting user's login and retain its terminal outcome."""
    if not isinstance(handle, _Handle):
        raise LoginError(codes.LOGIN_HANDLE_CLOSED)
    try:
        validate_user(user)
        validate_id(handle.mouth_id)
    except ConfigError as exc:
        raise LoginError(exc.code, exc.args_) from None
    forget_status(handle._config, handle.user, handle.mouth_id)
    with handle._lock:
        if user != handle.user:
            raise LoginError(codes.LOGIN_USER_MISMATCH)
        if handle._closed or handle._finishing:
            raise LoginError(codes.LOGIN_HANDLE_CLOSED)
        recheck = handle._code_sent or handle._child_outcome is not None
        handle._finishing = True
    try:
        if recheck:
            return _advance(handle)
        if handle.kind == "chatgpt" and code is not None:
            raise LoginError(codes.LOGIN_NOT_SUPPORTED)
        if handle.kind == "claude":
            if not login_code_acceptable(code):
                raise LoginError(codes.LOGIN_CODE_INVALID)
            data = memoryview((code + "\n").encode("utf-8"))
            while data:
                with handle._lock:
                    if handle._closed or time.monotonic() >= handle.deadline:
                        raise LoginError(handle._error or codes.LOGIN_TIMEOUT)
                    if handle._disposed:
                        raise LoginError(codes.LOGIN_FAILED)
                    try:
                        sent = os.write(handle.proc.stdin.fileno(), data)
                        data = data[sent:]
                    except BlockingIOError:
                        pass
                if data:
                    handle._stop.wait(0.01)
            with handle._lock:
                handle._code_sent = True
                handle.proc.stdin.close()
        finish_deadline = min(handle.deadline, time.monotonic() + CLAUDE_FINISH_WAIT) if handle.kind == "claude" else handle.deadline
        handle._exited.wait(max(0, finish_deadline - time.monotonic()))
        error = codes.LOGIN_TIMEOUT if time.monotonic() >= finish_deadline else None
        return _advance(handle, outcome="timeout" if error else None)
    except LoginError as exc:
        if exc.code in (codes.LOGIN_TIMEOUT, codes.LOGIN_FAILED):
            return _advance(handle, outcome="timeout" if exc.code == codes.LOGIN_TIMEOUT else "failed")
        # Input/usage errors are not login results. A waiting recheck never
        # accepts or validates another code.
        if exc.code in (codes.LOGIN_CODE_INVALID, codes.LOGIN_NOT_SUPPORTED):
            handle._close(exc.code)
        raise
    except (OSError, ValueError, subprocess.SubprocessError):
        return _advance(handle, outcome="failed")
    finally:
        with handle._lock:
            if not handle._recovering or handle._closed:
                handle._finishing = False


def _advance(handle, *, outcome=None, expired=False):
    """Decide every login outcome from saved status, regardless of child exit.

    outcome records only why an unlogged-in attempt failed. Unknown status
    remains retryable until the overall deadline's independent final check.
    The deadline timer can interrupt an ordinary check, but never overlap it.
    """
    with handle._ready:
        while handle._recovering and not handle._closed:
            handle._ready.wait()
        if handle._closed:
            if handle._terminal == ("logged_in", None):
                return _poll_result(handle)
            raise LoginError(handle._error or codes.LOGIN_HANDLE_CLOSED)
        expired = expired or time.monotonic() >= handle.deadline
        if handle._child_outcome is None:
            returncode = handle._observe_exit()
            if returncode is not None:
                outcome = "success" if returncode == 0 else "failed"
            elif outcome is None and (handle._disposed or handle._error):
                outcome = "failed"
            elif expired:
                outcome = "timeout"
            if outcome is None:
                return _waiting_result()
            handle._child_outcome = outcome
        if expired:
            handle._recovering = handle._finishing = True
            if handle._status_proc is not None:
                _stop_process(handle._status_proc)
                handle._observe_exit(handle._status_proc)
                handle._status_proc = None
        # Stop the group before checking, including after an ordinary exit.
        # Rechecks consult only the saved status, never the login child's life.
        handle._dispose()
        deadline = (time.monotonic() + LOGIN_STATUS_CHECK_TIMEOUT if expired
                    else handle.deadline)
    try:
        status = _check_status(handle, deadline, recovery=expired)
    except (LoginError, OSError, ValueError, subprocess.SubprocessError):
        status = {"status": "unknown"}
    with handle._ready:
        if not expired:
            while handle._recovering and not handle._closed:
                handle._ready.wait()
        if handle._closed:
            if handle._terminal == ("logged_in", None):
                return _poll_result(handle)
            raise LoginError(handle._error or codes.LOGIN_HANDLE_CLOSED)
        if status["status"] == "logged_in":
            handle._close(status="logged_in")
            return _poll_result(handle)
        if status["status"] in ("logged_out", "missing"):
            error = (codes.LOGIN_TIMEOUT if handle._child_outcome == "timeout"
                     else codes.LOGIN_FAILED)
            handle._close(error)
            raise LoginError(error)
        if expired:
            handle._close(codes.LOGIN_STATE_UNKNOWN)
            raise LoginError(codes.LOGIN_STATE_UNKNOWN)
        if time.monotonic() < handle.deadline:
            return _waiting_result()
    return _advance(handle, expired=True)


def _check_status(handle, deadline, *, recovery=False):
    """One cancellable status child; also usable after the login child is stopped."""
    def bounded_runner(args, **kwargs):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise LoginError(codes.LOGIN_TIMEOUT)
        with handle._lock:
            if handle._closed:
                raise LoginError(handle._error or codes.LOGIN_HANDLE_CLOSED)
            if handle._recovering != recovery:
                raise LoginError(codes.LOGIN_TIMEOUT)
            proc = subprocess.Popen(args, env=kwargs["env"], cwd=kwargs["cwd"],
                                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL, start_new_session=True)
            handle._remember_child(proc)
            handle._status_proc = proc
        try:
            wait_deadline = time.monotonic() + min(kwargs["timeout"], remaining)
            while True:
                with handle._ready:
                    # Reap under the same lock as stop_children's ownership
                    # check and signal; a concurrent wait must not release PID.
                    returncode = handle._observe_exit(proc)
                    if returncode is not None:
                        return subprocess.CompletedProcess(args, returncode)
                    wait_remaining = wait_deadline - time.monotonic()
                    if wait_remaining <= 0:
                        raise subprocess.TimeoutExpired(args, min(kwargs["timeout"], remaining))
                    handle._ready.wait(min(.01, wait_remaining))
        finally:
            with handle._lock:
                if handle._status_proc is proc:
                    _stop_process(proc)
                    handle._observe_exit(proc)
                    handle._status_proc = None
    return state(handle._config, handle.user, handle.mouth_id, runner=bounded_runner)


def _expire(handle):
    with handle._lock:
        if handle._closed or handle._recovering:
            return
    try:
        _advance(handle, expired=True)
    except LoginError:
        pass


def _waiting_result():
    return {"exists": True, "status": "waiting", "reason": None}


def _poll_result(handle):
    status, code = handle._terminal
    return {"exists": True, "status": status,
            "reason": {"code": code, "args": {}} if code else None}


def poll(handle, *, user):
    """Inspect login and repeat its terminal outcome for the initiating user."""
    if not isinstance(handle, _Handle):
        raise LoginError(codes.LOGIN_HANDLE_CLOSED)
    try:
        validate_user(user)
        validate_id(handle.mouth_id)
    except ConfigError as exc:
        raise LoginError(exc.code, exc.args_) from None
    result = _waiting_result()
    with handle._lock:
        if user != handle.user:
            raise LoginError(codes.LOGIN_USER_MISMATCH)
        if handle._closed:
            return _poll_result(handle)
        if handle._finishing:
            return result
        expired = time.monotonic() >= handle.deadline
        if (not expired and handle._child_outcome is None and not handle._disposed
                and ((handle.kind == "claude" and not handle._code_sent)
                     or handle._observe_exit() is None)):
            return result
        handle._finishing = True
    try:
        _advance(handle, expired=expired)
    except LoginError:
        # _advance owns terminal decisions, including status-check failures.
        pass
    finally:
        with handle._lock:
            if not handle._recovering or handle._closed:
                handle._finishing = False
    with handle._lock:
        return _poll_result(handle) if handle._closed else result


def cancel_all():
    """Stop all process-local logins, including in-flight status checks."""
    with _active_lock:
        handles = list(_active.values())
    for handle in handles:
        handle._close()


def cancel(handle):
    """Idempotently stop login and its process group without waiting on pipes."""
    if isinstance(handle, _Handle):
        try:
            validate_user(handle.user)
            validate_id(handle.mouth_id)
        except ConfigError as exc:
            handle._close()
            raise LoginError(exc.code, exc.args_) from None
        handle._close()


def validate_user(user):
    return validate_id(user, user=True)


def _unsafe():
    raise ConfigError("ログインの置き場を安全に使えない", code=codes.LOGIN_PATH_UNSAFE,
                      args_={"field": "login_root", "replacement": "0700"},
                      fix="利用者・口のフォルダをリンクでない書き込み可能な0700のフォルダにする", fix_en='Use writable, nonsymlink directories with mode 0700 for users and mouths')


def location(config, user, mouth_id, *, create=False):
    """Reject aliases, including links to another user inside the root."""
    validate_user(user)
    validate_id(mouth_id)
    root_value = config.get("login_root")
    if not isinstance(root_value, str) or not root_value:
        raise ConfigError("login_root が無い", code=codes.LOGIN_ROOT_MISSING,
                          fix="最上位に login_root を書く", fix_en='Specify top-level login_root')
    if not os.path.isabs(root_value):
        raise ConfigError("置き場を安全に使えない", code=codes.LOGIN_PATH_UNSAFE,
                          fix="login_root に絶対パスを指定する", fix_en='Specify an absolute path for login_root')
    root = Path(os.path.realpath(root_value))
    paths = [root, root / user, root / user / mouth_id, root / user / mouth_id / ".config"]
    kind = config.get("kind") or next((m["kind"] for m in config.get("mouths", ()) if m["id"] == mouth_id), None)
    if kind == "claude":
        paths.append(paths[3] / "anthropic")
    for path in paths:
        if path.is_symlink() or (path.exists() and not path.is_dir()):
            _unsafe()
        if create and not path.exists():
            # mkdir(parents=True) does not apply mode to missing parents.
            missing, parent = [], path
            while not parent.exists():
                if parent.is_symlink():
                    _unsafe()
                missing.append(parent)
                parent = parent.parent
            for part in reversed(missing):
                # Another caller (a second login of the same new user) may make the folder first: that is fine.
                # What may not be there is a link or a plain file put in the way, so look again before the chmod.
                try:
                    part.mkdir(mode=0o700, exist_ok=True)
                except FileExistsError:
                    _unsafe()
                if part.is_symlink() or not part.is_dir():
                    _unsafe()
                part.chmod(0o700)
        if path != root and path.exists():
            try:
                if path.stat().st_mode & 0o077:
                    path.chmod(0o700)
            except OSError:
                _unsafe()
        if path.exists() and path.resolve() != root.resolve() and not path.resolve().is_relative_to(root.resolve()):
            _unsafe()
    return paths[2]


def environment(kind, home):
    return child_env(extra=location_environment(kind, home))


def _platform():
    return sys.platform


def _os_home():
    import pwd
    return pwd.getpwuid(os.getuid()).pw_dir


def location_environment(kind, home, *, probe=False):
    """Explicit login locations; version probes retain their disposable HOME."""
    home = str(home)
    env = {"HOME": home, "XDG_CONFIG_HOME": str(Path(home) / ".config"),
           {"claude": "CLAUDE_CONFIG_DIR", "chatgpt": "CODEX_HOME"}[kind]: home}
    if kind == "claude":
        env["ANTHROPIC_CONFIG_DIR"] = str(Path(home) / ".config" / "anthropic")
        if not probe and _platform() == "darwin":
            env["HOME"] = _os_home()
    return env


def _mouth(config, mouth_id):
    validate_id(mouth_id)
    config = validate_config(config)
    mouth = next((m for m in config["mouths"] if m["id"] == mouth_id and m.get("enabled", True)), None)
    if mouth is None:
        raise ConfigError("口が無い", code=codes.MOUTH_NOT_FOUND, fix="有効な口の id を指定する", fix_en='Specify an enabled mouth id')
    if mouth["kind"] not in ("claude", "chatgpt"):
        raise ConfigError("ログインを使わない口", code=codes.LOGIN_NOT_APPLICABLE,
                          fix="claude または chatgpt の口を指定する", fix_en='Specify a claude or chatgpt mouth')
    return config, mouth


def command(config, user, mouth_id):
    """Return shell text only. Never receive or store authentication material."""
    config, mouth = _mouth(config, mouth_id)
    home = location(config, user, mouth_id)
    kind = mouth["kind"]
    exe = mouth.get("executable", "claude" if kind == "claude" else "codex")
    resolved = (resolve_executable(mouth, exe, mouth.get("search_paths", ()))
                or shutil.which(exe, path=os.environ.get("PATH", os.defpath)))
    if retired_executable_reason(exe) or retired_executable_reason(resolved):
        raise ConfigError("廃止した実行ファイル", code=codes.RETIRED_KIND,
                          fix="claude または codex の実行ファイルを指定する", fix_en='Specify a claude or codex executable')
    root = Path(os.path.realpath(config["login_root"]))
    parts = [root, root / user, home, home / ".config"]
    if kind == "claude":
        parts.append(home / ".config" / "anthropic")
    parent = root.parent
    while not parent.exists():
        parts.insert(0, parent)
        parent = parent.parent
    steps = []
    for part in parts:
        q = shlex.quote(str(part))
        # Existing owner permissions are not broadened; new folders get 0700.
        steps.append(f'test ! -L {q} && if test -d {q}; then chmod go-rwx {q}; else (umask 077; mkdir -p {q} && chmod 700 {q}); fi')
    env = location_environment(kind, home)
    if kind == "claude":
        env["BROWSER"] = "true"
    args = ["env", "-i", *(f"{k}={v}" for k, v in sorted(env.items())), resolved or exe,
            *(["auth", "login"] if kind == "claude" else ["login", "--device-auth", *CODEX_AUTH_ARGS])]
    steps.append(shlex.join(args))
    return " &&\n".join(steps)


class _TooManyCommands(OSError):
    """The commands of the login operations of one user and mouth that run now are at the limit (nothing was started)."""


def _runner(args, *, env, cwd, timeout):
    """Discard all status output and bound the wait even if descendants hold pipes.

    At most LOGIN_COMMANDS_PER_HOME of these run for one login home (one user and one mouth); the next one is refused at
    once, which a status check reads as "unknown" and a logout as a failure. This is the only place that counts them.
    """
    from .cli_common import LOGIN_COMMANDS_PER_HOME, _drop_command, _login_home, _take_command
    ticket = _take_command("login", _login_home(env), LOGIN_COMMANDS_PER_HOME)
    if ticket is None:
        raise _TooManyCommands("too many login commands are running")
    try:
        proc = subprocess.Popen(args, env=env, cwd=cwd, stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        try:
            return subprocess.CompletedProcess(args, proc.wait(timeout=timeout))
        finally:
            _stop_process(proc)
    finally:
        _drop_command(ticket)


def logout(config, user, mouth_id, *, runner=None):
    """Cancel waiting login and log out this home; never return child output.

    Like state, return exists/status/reason and accept a replaceable runner.
    LOGOUT_FAILED and LOGOUT_TIMEOUT describe authentication command failures.
    """
    return _logout(config, user, mouth_id, runner=runner)


def _retry_logout(config, user, mouth_id, *, runner=None):
    """Retry external credential deletion even when an empty home reports logged out."""
    return _logout(config, user, mouth_id, runner=runner, force=True)


def _logout(config, user, mouth_id, *, runner=None, force=False):
    return _logout_details(config, user, mouth_id, runner=runner, force=force)[0]


def _logout_details(config, user, mouth_id, *, runner=None, force=False):
    """Return the unchanged public mapping and evidence from its own branches."""
    config, mouth = _mouth(config, mouth_id)
    home = location(config, user, mouth_id)
    forget_status(config, user, mouth_id)
    try:
        return _logout_checked(config, mouth, user, mouth_id, home, runner, force)
    finally:
        forget_status(config, user, mouth_id)


def _logout_checked(config, mouth, user, mouth_id, home, runner, force):
    with _active_lock:
        handle = _active.get((user, mouth_id))
    if handle is not None:
        cancel(handle)
    result = {"exists": home.is_dir(), "status": "nothing_to_remove", "reason": None}
    attempted = False
    state_before = None

    def evidence(outcome, *, code=None, reason=None):
        return dict(attempted=attempted, outcome=outcome, code=code, reason=reason,
                    cleared=(outcome == "logged_out" or
                             (mouth["kind"] == "chatgpt" and
                              reason in ("not_logged_in", "no_home"))),
                    state_before=state_before)

    if not result["exists"]:
        return result, evidence("skipped", reason="no_home")
    deadline = time.monotonic() + LOGOUT_TIMEOUT
    timed_out = False

    def bounded_runner(args, *, _logout_command=False, **kwargs):
        nonlocal timed_out, attempted
        remaining = deadline - time.monotonic()
        try:
            if remaining <= 0:
                raise subprocess.TimeoutExpired(args, LOGOUT_TIMEOUT)
            if _logout_command:
                attempted = True
            return (runner or _runner)(args, **{**kwargs, "timeout": min(kwargs["timeout"], remaining)})
        except _TooManyCommands:
            attempted = False        # nothing was started
            raise
        except subprocess.TimeoutExpired:
            timed_out = True
            raise

    def failed(code):
        return ({**result, "status": "failed", "reason": {"code": code, "args": {}}},
                evidence("failed", code=code))

    status = state(config, user, mouth_id, runner=bounded_runner)
    state_before = status["status"]
    if timed_out or time.monotonic() >= deadline:
        return failed(codes.LOGOUT_TIMEOUT)
    if not force and status["status"] in ("missing", "logged_out"):
        return result, evidence("skipped", reason="not_logged_in")
    exe = resolve_executable(mouth, "claude" if mouth["kind"] == "claude" else "codex",
                             mouth.get("search_paths", ()))
    if retired_executable_reason(mouth.get("executable")) or retired_executable_reason(exe):
        return failed(codes.RETIRED_KIND)
    if not exe:
        return failed(codes.LOGOUT_FAILED)
    try:
        home = location(config, user, mouth_id, create=True)
        from .cli_common import PrivateTemp
        with PrivateTemp("llm-mouths-logout-", environment(mouth["kind"], home)) as cwd:
            completed = bounded_runner(
                [exe, *(["auth", "logout"] if mouth["kind"] == "claude" else ["logout", *CODEX_AUTH_ARGS])],
                env=environment(mouth["kind"], home), cwd=cwd, timeout=LOGOUT_TIMEOUT,
                _logout_command=True)
        if completed.returncode != 0:
            return failed(codes.LOGOUT_FAILED)
    except subprocess.TimeoutExpired:
        return failed(codes.LOGOUT_TIMEOUT)
    except (OSError, subprocess.SubprocessError):
        return failed(codes.LOGOUT_FAILED)
    return {**result, "status": "logged_out"}, evidence("logged_out")


def state(config, user, mouth_id, *, runner=None):
    config, mouth = _mouth(config, mouth_id)
    if user is not None:
        validate_user(user)
    result = {"exists": False, "status": "missing", "reason": {"code": codes.NO_LOGIN_FOR_USER, "args": {}}}
    if user is None:
        return result
    home = location(config, user, mouth_id)
    if not home.is_dir():
        return result
    result["exists"] = True
    kind = mouth["kind"]
    exe = resolve_executable(mouth, "claude" if kind == "claude" else "codex", mouth.get("search_paths", ()))
    status = "unknown"
    if exe and not retired_executable_reason(exe):
        def check():
            try:
                home = location(config, user, mouth_id, create=True)
                from .cli_common import PrivateTemp
                with PrivateTemp("llm-mouths-status-", environment(kind, home)) as cwd:
                    completed = (runner or _runner)(
                        [exe, *(["auth", "status"] if kind == "claude" else ["login", "status", *CODEX_AUTH_ARGS])],
                        env=environment(kind, home), cwd=cwd, timeout=LOGIN_STATUS_CHECK_TIMEOUT)
                return {0: "logged_in", 1: "logged_out"}.get(completed.returncode, "unknown")
            except (OSError, subprocess.SubprocessError):
                return "unknown"
        # A runner given by the caller is the caller's own business. The real command is limited: one check at
        # a time per user and mouth (concurrent callers share its answer) and a few at a time in all.
        status = check() if runner is not None else _limited_status(config, mouth, user, mouth_id, check)
    result.update(status=status, reason=None if status == "logged_in" else {
        "code": codes.LOGIN_STATE_UNKNOWN if status == "unknown" else codes.NO_LOGIN_FOR_USER, "args": {}})
    return result


# Status commands: for one user and mouth one runs at a time (a call that comes while it runs waits for its answer,
# for at most LOGIN_STATUS_CHECK_TIMEOUT + 5 seconds) and its answer is reused for STATE_REUSE_SECONDS. There is no limit
# shared by all users: the number of commands that run at once is the number of users and mouths, and one user's calls
# cannot keep another user's call from running. Whatever changes the login (start, finish, cancel, logout) forgets the answer.
STATE_REUSE_SECONDS = 10.0
_state_flights = {}
_state_recent = {}
_state_generation = {}   # (login_root, user, mouth_id) -> number raised by forget_status
_state_lock = threading.Lock()


class _StatusFlight:
    def __init__(self):
        self.done = threading.Event()
        self.status = "unknown"


def _status_key(config, mouth, user, mouth_id):
    return (os.path.realpath(config.get("login_root") or ""), user, mouth_id, str(mouth.get("executable")))


def forget_status(config, user, mouth_id):
    """Drop the remembered status of one user and mouth (the login has just changed)."""
    root = os.path.realpath(config.get("login_root") or "")
    with _state_lock:
        # A check that is running now began before the change: its answer must not be remembered, and a call that
        # comes after this must start a new check instead of waiting for that one.
        _state_generation[(root, user, mouth_id)] = _state_generation.get((root, user, mouth_id), 0) + 1
        for key in [k for k in _state_recent if k[:3] == (root, user, mouth_id)]:
            del _state_recent[key]
        for key in [k for k in _state_flights if k[:3] == (root, user, mouth_id)]:
            del _state_flights[key]


def _limited_status(config, mouth, user, mouth_id, check):
    key = _status_key(config, mouth, user, mouth_id)
    with _state_lock:
        recent = _state_recent.get(key)
        if recent is not None and time.monotonic() < recent[0]:
            return recent[1]
        flight = _state_flights.get(key)
        leader = flight is None
        if leader:
            flight = _state_flights[key] = _StatusFlight()
        generation = _state_generation.get(key[:3], 0)
    if not leader:
        flight.done.wait(LOGIN_STATUS_CHECK_TIMEOUT + 5)
        return flight.status
    try:
        flight.status = check()
        if flight.status != "unknown":
            with _state_lock:
                now = time.monotonic()
                if len(_state_recent) >= 256:       # the answers of other users and mouths that have expired are dropped
                    for stale in [k for k, (until, _) in _state_recent.items() if until <= now]:
                        del _state_recent[stale]
                if _state_generation.get(key[:3], 0) == generation:   # the login did not change while it ran
                    _state_recent[key] = (now + STATE_REUSE_SECONDS, flight.status)
        return flight.status
    finally:
        with _state_lock:
            if _state_flights.get(key) is flight:
                del _state_flights[key]
        flight.done.set()
