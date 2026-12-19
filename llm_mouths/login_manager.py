"""Thread-safe, process-local login jobs and account-home cleanup.

Token, result, worker and retirement state belongs to each manager. The underlying
login module owns CLI processes. Use one manager per login_root in one process.
"""
import asyncio
from collections import Counter
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass, field, fields, replace
import logging
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import threading
import time
from types import SimpleNamespace
from weakref import WeakSet

from . import codes, login
from .config import ConfigError


_HOME_REMOVAL_ATTEMPTS = 5
_HOME_REMOVAL_RETRY_DELAY = 0.02
_HOME_REMOVAL_CHILD_TIMEOUT = 0.5
_HOME_REMOVAL_CHILD_POLL_DELAY = 0.01


class LoginManagerError(login.LoginError):
    """Stable code and a copied mapping of safe display arguments."""


@dataclass(frozen=True, eq=False)
class Retirement:
    """Opaque ownership of one manager's retirement; compare by identity."""
    user: str
    _identity: object = field(default_factory=object, init=False, repr=False)


@dataclass(frozen=True)
class DrainResult:
    drained: bool
    unfinished: tuple[str, ...]


@dataclass(frozen=True)
class LogoutOutcome:
    attempted: bool
    outcome: str
    code: str | None
    reason: str | None
    cleared: bool
    # Status seen before the logout command ("logged_in", "logged_out", "missing", "unknown"); None if not checked.
    state_before: str | None = field(default=None, compare=False)


def _result_repr(self):
    """Like the dataclass repr, but the user id is shortened to 8 characters (as in component logs)."""
    parts = []
    for item in fields(self):
        value = getattr(self, item.name)
        if item.name == 'user' and isinstance(value, str):
            value = value[:8]
        parts.append(f'{item.name}={value!r}')
    return f'{type(self).__name__}({", ".join(parts)})'


@dataclass(frozen=True)
class RemovalResult:
    removed: bool
    deferred: bool
    logout: dict[str, str | None]
    mouth_id: str | None = None
    logouts: dict[str, LogoutOutcome] = field(default_factory=dict, compare=False)
    home: str = field(default="", compare=False)
    settled: bool = field(default=False, compare=False)
    user: str | None = field(default=None, compare=False)

    __repr__ = _result_repr


@dataclass(frozen=True)
class DetachResult:
    drained: bool
    removed: bool
    deferred: bool
    logout: str | None
    mouth_id: str
    logouts: dict[str, LogoutOutcome] = field(default_factory=dict, compare=False)
    home: str = field(default="", compare=False)
    settled: bool = field(default=False, compare=False)
    user: str | None = field(default=None, compare=False)

    __repr__ = _result_repr


@dataclass(frozen=True)
class LogoutRetryResult:
    status: str
    reason: str | None
    logouts: dict[str, LogoutOutcome] = field(default_factory=dict, compare=False)
    home: str = field(default="", compare=False)
    settled: bool = field(default=False, compare=False)
    user: str | None = field(default=None, compare=False)
    mouth_id: str | None = field(default=None, compare=False)

    __repr__ = _result_repr


@dataclass
class _MouthOperation:
    logout: bool = True
    deferred: bool = False
    active: bool = False
    retired: bool = False


# A string-compatible default distinguishes omission from an explicit code.
class _DefaultClosedCode(str):
    pass


_DEFAULT_CLOSED_CODE = _DefaultClosedCode(codes.ACCOUNT_DELETING)


@dataclass(repr=False)
class PendingLogin:
    user: str
    mouth_id: str
    kind: str
    handle: object
    deadline: float
    url: str = ""
    code: str | None = None
    waiting: bool = False
    finishing: bool = False
    cancelling: bool = False
    polling: bool = False


# Retained login handles (see LoginManager._forget_finished_handles): the most kept per user when their children cannot be verified.
_KNOWN_HANDLES_PER_USER = 32


class LoginManager:
    def __init__(self, registry, *, on_login=None, finish_limit=8, poll_limit=4,
                 result_ttl=300.0, purge_timeout=15.0, shutdown_timeout=3.0,
                 clock=time.monotonic, logger=None, on_removal=None,
                 removal_attempts=_HOME_REMOVAL_ATTEMPTS,
                 removal_retry_delay=_HOME_REMOVAL_RETRY_DELAY):
        self.registry, self.on_login = registry, on_login
        self.on_removal = on_removal
        self.removal_attempts, self.removal_retry_delay = removal_attempts, removal_retry_delay
        self.finish_limit, self.poll_limit = finish_limit, poll_limit
        self.result_ttl, self.purge_timeout = result_ttl, purge_timeout
        self.shutdown_timeout, self.clock = shutdown_timeout, clock
        self.logger = logger if logger is not None else logging.getLogger("llm_mouths.login_manager")
        self._login_lock = threading.RLock()
        self._start_condition = threading.Condition(self._login_lock)
        self._login_tokens, self._login_results = {}, {}
        self._result_mouths = {}
        self._starting, self._login_jobs, self._user_work = {}, {}, {}
        self._retired_users = {}
        self._released_retirements = WeakSet()
        self._late_home_removals = {}
        self._removing = {}
        self._removal_jobs = set()
        self._failed_removals = set()
        self._failed_logouts = set()
        self._detaching = {}
        self._known_login_handles = {}
        self._cleanup_timer = self._login_executor = self._poll_executor = None
        self._poll_slots = threading.BoundedSemaphore(poll_limit)
        self._login_stopping = False

    @staticmethod
    def _call(operation, *args, **kwargs):
        try:
            return operation(*args, **kwargs)
        except (login.LoginError, ConfigError) as exc:
            raise LoginManagerError(exc.code, exc.args_) from None

    def _user_is_busy(self, user):
        return (user in self._starting or user in self._login_jobs or user in self._user_work
                or any(u == user and op.active for (u, _), op in self._detaching.items()))

    def _prune_logins(self, now):
        for token, (_, _, expiry) in list(self._login_results.items()):
            if expiry <= now:
                del self._login_results[token]
                self._result_mouths.pop(token, None)
        for token, entry in list(self._login_tokens.items()):
            if entry.deadline + self.result_ttl <= now:
                del self._login_tokens[token]

    def _schedule_login_cleanup(self):
        if self._cleanup_timer is not None:
            return
        expiries = [entry.deadline + self.result_ttl for entry in self._login_tokens.values()]
        expiries.extend(expiry for _, _, expiry in self._login_results.values())
        if expiries:
            self._cleanup_timer = threading.Timer(max(0, min(expiries) - self.clock()), self._clean_logins)
            self._cleanup_timer.daemon = True
            self._cleanup_timer.start()

    def _clean_logins(self):
        with self._login_lock:
            if self._cleanup_timer is threading.current_thread():
                self._cleanup_timer = None
                self._prune_logins(self.clock())
                self._schedule_login_cleanup()
        self._forget_finished_handles()

    def _forget_finished_handles(self, user=None):
        """Drop retained handles whose login is over and whose children are gone.

        A handle is kept after its token ends so that removing the account can still stop what is left of
        its children. Once the login is closed and `stop_children` finds nothing left, the handle is of no
        more use. A handle whose children cannot be verified stays, but only the newest
        _KNOWN_HANDLES_PER_USER of them per user (a live login is never dropped).
        """
        with self._login_lock:
            live = {id(entry.handle) for entry in self._login_tokens.values()}
            candidates = [(owner, key, handle) for owner, handles in self._known_login_handles.items()
                          if user is None or owner == user
                          for key, handle in handles.items()
                          if key not in live and getattr(handle, '_closed', False)
                          and not getattr(handle, '_finishing', False)]
        finished = []
        for owner, key, handle in candidates:
            try:
                if login.stop_children(handle) in ('gone', 'stopped'):
                    finished.append((owner, key))
            except Exception:
                self.logger.warning('login_handle_check_failed user=%s', owner[:8])
        with self._login_lock:
            live = {id(entry.handle) for entry in self._login_tokens.values()}
            for owner, key in finished:
                handles = self._known_login_handles.get(owner)
                if handles is not None and key not in live:
                    handles.pop(key, None)
            for owner, handles in list(self._known_login_handles.items()):
                for key in [k for k in handles if k not in live][:max(0, len(handles) - _KNOWN_HANDLES_PER_USER)]:
                    del handles[key]
                if not handles:
                    del self._known_login_handles[owner]

    def _record_result(self, token, entry, result):
        del self._login_tokens[token]
        # The component exposes no completion timestamp for results first seen by poll.
        completed = min(self.clock(), entry.deadline)
        self._login_results[token] = (entry.user, result, completed + self.result_ttl)
        self._result_mouths[token] = entry.mouth_id
        # A completed result can expire before the next abandoned-start cleanup.
        self._reset_login_cleanup()

    def _reset_login_cleanup(self):
        if self._cleanup_timer is not None:
            self._cleanup_timer.cancel()
            self._cleanup_timer = None
        self._schedule_login_cleanup()

    def _start_finished(self, user, marker):
        with self._start_condition:
            starts = self._starting.get(user)
            if starts is not None and marker in starts:
                del starts[marker]
                if not starts:
                    del self._starting[user]
                self._start_condition.notify_all()
            removal = self._take_late_home_removal(user)
        if removal is not None:
            self._launch_removal(user, removal)

    def _save_login_status(self, token, entry, status):
        state = status["status"]
        if state == "waiting":
            return
        result = {"state": state}
        if state == "logged_in":
            with self._login_lock:
                if (self._login_tokens.get(token) is not entry or entry.cancelling
                        or entry.user in self._retired_users):
                    return
            try:
                if self.on_login is not None:
                    self.on_login(entry.user, entry.mouth_id)
            except Exception:
                self.logger.warning("login_history_failed mouth=%s user=%s", entry.mouth_id, entry.user[:8])
                return
            result.update(mouth_id=entry.mouth_id, login={"exists": status["exists"], "status": state})
        elif state == "failed":
            result.update(status["reason"])
        with self._login_lock:
            if self._login_tokens.get(token) is entry and not entry.cancelling:
                self._record_result(token, entry, result)

    def _finish_status(self, entry, code):
        try:
            return login.finish(entry.handle, code, user=entry.user)
        except (login.LoginError, ConfigError) as exc:
            # If expiry won the race, poll supplies the retained reason.
            if exc.code == codes.LOGIN_HANDLE_CLOSED:
                return
            return {"status": "failed", "reason": {"code": exc.code, "args": exc.args_}}
        except Exception:
            return {"status": "failed", "reason": {"code": codes.LOGIN_FAILED, "args": {}}}

    def _finish_login(self, token, entry, code):
        status = self._finish_status(entry, code)
        # A waiting result leaves the token reserved for the existing poll path.
        if status is not None:
            self._save_login_status(token, entry, status)

    def _login_job_done(self, entry, future, *, polling=False):
        with self._start_condition:
            jobs = self._login_jobs[entry.user]
            del jobs[future]
            if not jobs:
                del self._login_jobs[entry.user]
            if polling:
                entry.polling = False
                self._poll_slots.release()
            else:
                entry.finishing = False
            removal = self._take_late_home_removal(entry.user)
            self._start_condition.notify_all()
        if removal is not None:
            self._launch_removal(entry.user, removal)

    def _owned_login(self, user, token):
        entry = self._login_tokens.get(token)
        if entry is None or entry.user != user or user in self._retired_users:
            raise LoginManagerError(codes.LOGIN_HANDLE_CLOSED)
        return entry

    def finish(self, user, token, code):
        """Reserve completion capacity and submit Claude's code off the request loop."""
        future = None
        with self._login_lock:
            entry = self._owned_login(user, token)
            if entry.cancelling:
                raise LoginManagerError(codes.LOGIN_HANDLE_CLOSED)
            if entry.waiting:
                return {"state": "waiting"}
            if entry.kind == "claude" and isinstance(code, str) and len(code) > login.MAX_LOGIN_CODE_BYTES:
                raise LoginManagerError(codes.LOGIN_CODE_INVALID)      # before a slot is reserved
            now = self.clock()
            if now >= entry.deadline:
                raise LoginManagerError(codes.LOGIN_HANDLE_CLOSED)
            # The component may still be doing its final check after the deadline.
            waiting = [
                e for e in self._login_tokens.values() if e.waiting
                and (e.finishing or e.polling or now < e.deadline + login.LOGIN_STATUS_CHECK_TIMEOUT)
            ]
            # One finish per user. Only a finish that holds something counts toward the limit: a Claude
            # code being sent, a status check, or a Claude finish still inside its checking time. A ChatGPT
            # token that was only marked as finished holds nothing, so marks from many accounts cannot
            # fill the capacity other users need to send their Claude code.
            counted = [e for e in waiting if e.kind == "claude" or e.finishing or e.polling]
            if len(counted) >= self.finish_limit or any(e.user == user for e in waiting):
                raise LoginManagerError(codes.LOGIN_BUSY)
            if entry.kind == "claude":
                if self._login_executor is None:
                    self._login_executor = ThreadPoolExecutor(max_workers=self.finish_limit, thread_name_prefix="llm-login")
                future = self._login_executor.submit(self._finish_login, token, entry, code)
                entry.finishing = True
                self._login_jobs.setdefault(user, {})[future] = entry
            entry.waiting = True
        if future is not None:
            future.add_done_callback(lambda done: self._login_job_done(entry, done))
        return {"state": "waiting"}

    def _result_for(self, user, token):
        saved = self._login_results.get(token)
        if saved is not None and saved[0] == user:
            return saved[1]
        self._owned_login(user, token)
        return {"state": "waiting"}

    def _poll_login(self, token, entry):
        status = self._call(login.poll, entry.handle, user=entry.user)
        self._save_login_status(token, entry, status)
        with self._login_lock:
            self._prune_logins(self.clock())
            return deepcopy(self._result_for(entry.user, token))

    def _cancel_login(self, user, token):
        with self._login_lock:
            entry = self._owned_login(user, token)
            if entry.cancelling:
                raise LoginManagerError(codes.LOGIN_HANDLE_CLOSED)
            entry.cancelling = True
        try:
            self._call(login.cancel, entry.handle)
        finally:
            with self._login_lock:
                if self._login_tokens.get(token) is entry:
                    self._record_result(token, entry, {"state": "cancelled"})

    def _mouth(self, mouth_id):
        mouth = self.registry.get(mouth_id)
        if mouth is None:
            raise LoginManagerError(codes.MOUTH_NOT_FOUND)
        return mouth

    def begin_start(self, user, mouth_id):
        """Reserve a start; return an opaque, manager-owned marker."""
        self._call(login.validate_user, user)
        with self._login_lock:
            if self._login_stopping:
                raise LoginManagerError(codes.LOGIN_HANDLE_CLOSED)
            if user in self._retired_users or user in self._removing:
                raise LoginManagerError(codes.ACCOUNT_DELETING)
            if (user, mouth_id) in self._detaching:
                raise LoginManagerError(codes.LOGIN_DETACHING)
            self._mouth(mouth_id)
            self._prune_logins(self.clock())
            if (mouth_id in self._starting.get(user, {}).values() or any(
                    e.user == user and e.mouth_id == mouth_id and not e.cancelling
                    and self.clock() < e.deadline for e in self._login_tokens.values())):
                raise LoginManagerError(codes.LOGIN_IN_PROGRESS)
            marker = threading.Event()
            self._starting.setdefault(user, {})[marker] = mouth_id
            return marker

    def run_start(self, marker):
        """Block while login.start obtains the URL and optional device code."""
        with self._login_lock:
            owned = next(((u, starts[marker]) for u, starts in self._starting.items()
                          if marker in starts), None)
            if owned is None:
                raise LoginManagerError(codes.LOGIN_HANDLE_CLOSED)
            user, mouth_id = owned
            # Prevent a marker from being run twice while retaining its cancellation event.
            if getattr(marker, '_running', False):
                raise LoginManagerError(codes.LOGIN_HANDLE_CLOSED)
            marker._running = True
        try:
            if marker.is_set():
                raise LoginManagerError(codes.LOGIN_HANDLE_CLOSED)
            mouth = self._mouth(mouth_id)
            started = self.clock()
            result = self._call(login.start, self.registry.config, user, mouth_id)
            timeout = (login.CLAUDE_LOGIN_TIMEOUT if mouth.mouth_kind == 'claude'
                       else login.CHATGPT_LOGIN_TIMEOUT)
            token = secrets.token_urlsafe(32)
            with self._login_lock:
                self._known_login_handles.setdefault(user, {})[id(result.handle)] = result.handle
                if marker in self._starting.get(user, ()) and not marker.is_set():
                    self._login_tokens[token] = PendingLogin(
                        user, mouth_id, mouth.mouth_kind, result.handle,
                        started + timeout, result.url, result.code)
                    self._reset_login_cleanup()
                    return {'handle': token, 'url': result.url, 'code': result.code,
                            'kind': mouth.mouth_kind,
                            'expires_in_ms': max(0, int((started + timeout - self.clock()) * 1000))}
            try:
                login.cancel(result.handle)
            except Exception:
                self.logger.warning('login_purge_cancel_failed mouth=%s user=%s', mouth_id, user[:8])
            raise LoginManagerError(codes.LOGIN_HANDLE_CLOSED)
        finally:
            self._start_finished(user, marker)
            self._forget_finished_handles(user)

    def abort_start(self, marker):
        """Invalidate a marker; an already running start still counts until it exits."""
        with self._login_lock:
            owner = next((u for u, starts in self._starting.items() if marker in starts), None)
            if owner is None:
                return
            marker.set()
            running = getattr(marker, '_running', False)
        if not running:
            self._start_finished(owner, marker)

    def start(self, user, mouth_id):
        """Blocking convenience form of begin_start and run_start."""
        return self.run_start(self.begin_start(user, mouth_id))

    def poll_begin(self, user, token):
        """Return a result or Future without queueing behind occupied poll slots."""
        with self._login_lock:
            self._prune_logins(self.clock())
            result = self._result_for(user, token)
            if result['state'] != 'waiting':
                return deepcopy(result)
            entry = self._login_tokens[token]
            if (entry.finishing or entry.cancelling or any(
                    job.polling for job in self._login_jobs.get(user, {}).values())):
                return result
            if not self._poll_slots.acquire(blocking=False):
                return result
            try:
                if self._poll_executor is None:
                    self._poll_executor = ThreadPoolExecutor(
                        max_workers=self.poll_limit, thread_name_prefix='llm-login-poll')
                future = self._poll_executor.submit(self._poll_login, token, entry)
            except Exception:
                self._poll_slots.release()
                raise
            entry.polling = True
            self._login_jobs.setdefault(user, {})[future] = entry
        future.add_done_callback(lambda done: self._login_job_done(entry, done, polling=True))
        return future

    def poll(self, user, token):
        """Block until this poll's status check finishes."""
        result = self.poll_begin(user, token)
        return result.result() if isinstance(result, Future) else result

    def poll_result(self, user, token):
        """Read the owned saved result after an asynchronous poll has completed."""
        with self._login_lock:
            self._prune_logins(self.clock())
            return deepcopy(self._result_for(user, token))

    def cancel(self, user, token):
        """Cancel an owned login (may block for CLI cleanup)."""
        with self.work(user, self._cancel_mouth(user, token), closed_code=codes.LOGIN_HANDLE_CLOSED):
            return self._cancel_login(user, token)

    def _cancel_mouth(self, user, token):
        with self._login_lock:
            return self._owned_login(user, token).mouth_id

    def state(self, user, mouth_id):
        """Block for login.state and add the current owned pending token."""
        mouth = self._mouth(mouth_id)
        with self.work(user, mouth_id):
            status = self._call(login.state, self.registry.config, user, mouth_id, runner=mouth.login_runner)
        result = {'mouth_id': mouth_id, 'exists': status['exists'], 'status': status['status'],
                  'reason': status.get('reason')}
        with self._login_lock:
            now = self.clock()
            for token, entry in reversed(self._login_tokens.items()):
                if (entry.user == user and entry.mouth_id == mouth_id and now < entry.deadline
                        and not entry.cancelling and user not in self._retired_users):
                    result['pending'] = {
                        'handle': token, 'phase': 'waiting' if entry.waiting else 'started',
                        'expires_in_ms': max(0, int((entry.deadline - now) * 1000)),
                        'kind': entry.kind, 'url': entry.url}
                    if entry.kind == 'chatgpt':
                        result['pending']['code'] = entry.code
                    break
        return result

    def pending_handles(self, user):
        with self._login_lock:
            self._prune_logins(self.clock())
            return [token for token, e in self._login_tokens.items() if e.user == user]

    def open(self):
        with self._login_lock:
            self._login_stopping = False

    def cancel_all(self):
        """Block up to shutdown_timeout for component cancellation; stop executors."""
        with self._start_condition:
            self._login_stopping = True
            mouths = {entry.mouth_id for entry in self._login_tokens.values()}
            self._login_tokens.clear()
            self._login_results.clear()
            self._result_mouths.clear()
            for starts in self._starting.values():
                for marker in starts:
                    marker.set()
            self._start_condition.notify_all()
            if self._cleanup_timer is not None:
                self._cleanup_timer.cancel()
                self._cleanup_timer = None
            executors = self._login_executor, self._poll_executor
            self._login_executor = self._poll_executor = None
        done = Future()
        def stop():
            try:
                login.cancel_all()
            except BaseException as exc:
                done.set_exception(exc)
            else:
                done.set_result(None)
        threading.Thread(target=stop, daemon=True).start()
        try:
            done.result(timeout=self.shutdown_timeout)
        except login.LoginError as exc:
            code = exc.code
        except (TimeoutError, subprocess.TimeoutExpired):
            code = codes.LOGIN_TIMEOUT
        except Exception:
            code = codes.LOGIN_FAILED
        else:
            code = None
        finally:
            for executor in executors:
                if executor is not None:
                    executor.shutdown(wait=False, cancel_futures=True)
        if code is not None:
            for mouth_id in sorted(mouths) or ['-']:
                self.logger.warning('LLM login cancel: code=%s mouth=%s', code, mouth_id)

    def cancel_user(self, user):
        """Mark and dispatch cancellations without waiting for CLI cleanup."""
        self._cancel_scope(user)

    def _cancel_scope(self, user, mouth_id=None):
        self._call(login.validate_user, user)
        with self._start_condition:
            for marker, mid in self._starting.get(user, {}).items():
                if mouth_id is None or mid == mouth_id:
                    marker.set()
            entries = {id(e): e for e in self._login_jobs.get(user, {}).values()
                       if mouth_id is None or e.mouth_id == mouth_id}
            for token, entry in list(self._login_tokens.items()):
                if entry.user == user and (mouth_id is None or entry.mouth_id == mouth_id):
                    entries[id(entry)] = self._login_tokens.pop(token)
            for token, (owner, _, _) in list(self._login_results.items()):
                if owner == user and (mouth_id is None or self._result_mouths.get(token) == mouth_id):
                    del self._login_results[token]
                    self._result_mouths.pop(token, None)
            # Count cancellation itself so drain cannot race its process cleanup.
            cancellations = []
            for entry in entries.values():
                if not entry.cancelling:
                    entry.cancelling = True
                    future = Future()
                    self._login_jobs.setdefault(user, {})[future] = entry
                    cancellations.append((entry, future))
            self._reset_login_cleanup()
        for entry, future in cancellations:
            def stop(entry=entry, future=future):
                try:
                    login.cancel(entry.handle)
                except Exception:
                    self.logger.warning('login_purge_cancel_failed mouth=%s user=%s', entry.mouth_id, user[:8])
                finally:
                    self._login_job_done(entry, future)
                    future.set_result(None)
            threading.Thread(target=stop, daemon=True).start()

    def retire(self, user):
        """Own a new stop mark; cancel pending logins without waiting."""
        self._call(login.validate_user, user)
        with self._login_lock:
            if user in self._retired_users or user in self._removing:
                raise LoginManagerError(codes.ACCOUNT_DELETING)
            retirement = Retirement(user)
            self._retired_users[user] = retirement
            for key, op in list(self._detaching.items()):
                if key[0] == user:
                    op.retired = True
                    if op.deferred:
                        del self._detaching[key]
            self._start_condition.notify_all()
        self.cancel_user(user)
        return retirement

    def _check_retirement(self, user, retirement):
        if (not isinstance(retirement, Retirement) or retirement.user != user
                or self._retired_users.get(user) is not retirement):
            raise LoginManagerError(codes.RETIREMENT_MISMATCH)

    @staticmethod
    def _blocking_guard():
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return
        raise LoginManagerError(codes.BLOCKING_IN_EVENT_LOOP)

    def drain(self, user, retirement, *, timeout=None):
        """Block for all counted user work, returning unfinished mouth ids on timeout."""
        self._blocking_guard()
        self._call(login.validate_user, user)
        deadline = self.clock() + (self.purge_timeout if timeout is None else timeout)
        with self._start_condition:
            self._check_retirement(user, retirement)
            while self._user_is_busy(user):
                remaining = deadline - self.clock()
                if remaining <= 0:
                    break
                self._start_condition.wait(remaining)
                self._check_retirement(user, retirement)
            unfinished = tuple(sorted(
                {e.mouth_id for e in self._login_jobs.get(user, {}).values()}
                | set(self._starting.get(user, {}).values()) | set(self._user_work.get(user, {}))
                | {mid for (owner, mid), op in self._detaching.items() if owner == user and op.active}))
        for mouth_id in unfinished:
            self.logger.warning('login_purge_timeout mouth=%s user=%s', mouth_id, user[:8])
        return DrainResult(not unfinished, unfinished)

    def _take_late_home_removal(self, user, owner=None):
        self._launch_ready_detaches(user)
        if (self._user_is_busy(user) or user in self._retired_users
                or user in self._removal_jobs):
            return None
        for retirement, (logout, committed) in self._late_home_removals.items():
            if (retirement.user == user and committed
                    and (owner is None or retirement is owner)
                    and self._removing.get(user, retirement) is retirement):
                del self._late_home_removals[retirement]
                self._removing[user] = retirement
                self._removal_jobs.add(user)
                return retirement, logout
        return None

    def _removal_finished(self, user):
        with self._start_condition:
            del self._removing[user]
            self._removal_jobs.remove(user)
            removal = self._take_late_home_removal(user)
            self._start_condition.notify_all()
        if removal is not None:
            self._launch_removal(user, removal)

    def _launch_removal(self, user, reservation):
        retirement, logout = reservation
        def remove():
            try:
                result = self._record_removal(user, self._remove_login_home(user, logout=logout))
                if self.on_removal is not None:
                    try:
                        self.on_removal(user, result)
                    except Exception:
                        self.logger.warning('login_removal_callback_failed user=%s', user[:8])
            finally:
                self._removal_finished(user)
        threading.Thread(target=remove, daemon=True).start()

    def remove_home(self, user, retirement, *, logout=True):
        """Remove an owned retirement's home, or reserve removal while busy."""
        self._blocking_guard()
        self._call(login.validate_user, user)
        with self._login_lock:
            self._check_retirement(user, retirement)
            if self._user_is_busy(user) or user in self._removing:
                self._late_home_removals[retirement] = (logout, False)
                return self._deferred_result(user, logout=logout)
            self._late_home_removals.pop(retirement, None)
            self._removing[user] = retirement
            self._removal_jobs.add(user)
        try:
            return self._record_removal(user, self._remove_login_home(user, logout=logout))
        finally:
            self._removal_finished(user)

    def _login_specs(self, mouth_id=None):
        """Cleanup covers configured login mouths, including disabled ones."""
        return tuple(m for m in self.registry.config['mouths']
                     if m['kind'] in ('claude', 'chatgpt')
                     and (mouth_id is None or m['id'] == mouth_id))

    def _target_mouths(self, mouth_id=None):
        return tuple(m['id'] for m in self._login_specs(mouth_id))

    def _settled(self, user, home, deferred, drained, logouts, mouth_ids):
        with self._login_lock:
            return bool(user is not None and mouth_ids and logouts
                        and home in ('removed', 'absent') and not deferred and drained
                        and all(mid in logouts and logouts[mid].cleared
                                and (user, mid) not in self._failed_logouts
                                for mid in mouth_ids)
                        # Evidence for folders that are not in the configuration counts too.
                        and all(item.cleared for item in logouts.values()))

    def is_settled(self, result):
        """Recheck result evidence against the current external-failure snapshot."""
        return self._settled(result.user, result.home, getattr(result, 'deferred', False),
                             getattr(result, 'drained', True), result.logouts,
                             self._target_mouths(result.mouth_id))

    def _complete_result(self, result):
        return replace(result, settled=self.is_settled(result))

    def _skipped_logouts(self, mouth_id=None, *, requested=False):
        return {mid: LogoutOutcome(False, 'skipped', None, None if requested else 'not_requested', False)
                for mid in self._target_mouths(mouth_id)}

    def _deferred_result(self, user, mouth_id=None, *, logout=True):
        details = dict(logouts=self._skipped_logouts(mouth_id, requested=logout), home='deferred', user=user)
        if mouth_id is not None:
            return self._complete_result(DetachResult(False, False, True, None, mouth_id, **details))
        return self._complete_result(RemovalResult(False, True, {}, **details))

    def _detach_result(self, result):
        return self._complete_result(DetachResult(
            True, result.removed, result.deferred, result.logout.get(result.mouth_id),
            result.mouth_id, logouts=result.logouts, home=result.home, user=result.user))

    def _record_removal(self, user, result):
        with self._login_lock:
            if result.removed:
                self._failed_removals.discard(user)
            else:
                self._failed_removals.add(user)
        return result

    def failed_removals(self) -> tuple[str, ...]:
        """Return a process-local snapshot; applications persist failures in their DB."""
        with self._login_lock:
            return tuple(sorted(self._failed_removals))

    def retry_removal(self, user, *, logout=False) -> RemovalResult:
        """Retry only after the application confirms the user is deleted in its DB."""
        self._blocking_guard()
        retirement = self.retire(user)
        try:
            self.drain(user, retirement)
            return self.remove_home(user, retirement, logout=logout)
        finally:
            self.release(user, retirement, deleted=True)

    def _mouth_is_busy(self, user, mouth_id):
        return (mouth_id in self._starting.get(user, {}).values()
                or any(e.mouth_id == mouth_id for e in self._login_jobs.get(user, {}).values())
                or bool(self._user_work.get(user, {}).get(mouth_id)))

    @staticmethod
    def _check_mouth_operation(operation):
        if operation is not None and operation.retired:
            raise LoginManagerError(codes.ACCOUNT_DELETING)

    def _reserve_mouth(self, user, mouth_id, *, logout=True):
        self._call(login.validate_user, user)
        with self._login_lock:
            if user in self._retired_users or user in self._removing:
                raise LoginManagerError(codes.ACCOUNT_DELETING)
            if (user, mouth_id) in self._detaching:
                raise LoginManagerError(codes.LOGIN_DETACHING)
            mouth = self._mouth(mouth_id)
            if mouth.mouth_kind not in ('claude', 'chatgpt'):
                raise LoginManagerError(codes.LOGIN_NOT_APPLICABLE)
            operation = _MouthOperation(logout=logout)
            self._detaching[user, mouth_id] = operation
            return operation

    def _mouth_operation_finished(self, user, mouth_id, operation):
        with self._start_condition:
            if self._detaching.get((user, mouth_id)) is operation:
                del self._detaching[user, mouth_id]
            removal = self._take_late_home_removal(user)
            self._start_condition.notify_all()
        if removal is not None:
            self._launch_removal(user, removal)

    def _detach_remove(self, user, mouth_id, operation):
        result = self._remove_login_home(user, logout=operation.logout,
                                         mouth_id=mouth_id, operation=operation)
        # A successful mouth removal cannot clear a failure for another mouth.
        if not result.removed:
            with self._login_lock:
                self._failed_removals.add(user)
        return result

    def _launch_ready_detaches(self, user):
        # Called with the condition lock, on each counted job's completion.
        for (owner, mouth_id), operation in tuple(self._detaching.items()):
            if (owner != user or not operation.deferred or operation.retired
                    or self._mouth_is_busy(user, mouth_id)):
                continue
            operation.deferred = False
            operation.active = True
            def remove(mid=mouth_id, op=operation):
                result = None
                try:
                    # The notification keeps dev16's type (RemovalResult with mouth_id); it carries the new fields too.
                    result = self._detach_remove(user, mid, op)
                except LoginManagerError:
                    # Retirement owns cleanup once it has preempted this job.
                    pass
                finally:
                    self._mouth_operation_finished(user, mid, op)
                if result is not None and self.on_removal is not None:
                    try:
                        self.on_removal(user, result)
                    except Exception:
                        self.logger.warning('login_removal_callback_failed user=%s', user[:8])
            threading.Thread(target=remove, daemon=True).start()

    def detach_mouth(self, user, mouth_id, *, timeout=None, logout=True) -> DetachResult:
        """Cancel and drain one login mouth before removing only its home."""
        self._blocking_guard()
        operation = self._reserve_mouth(user, mouth_id, logout=logout)
        deferred = False
        try:
            self._cancel_scope(user, mouth_id)
            deadline = self.clock() + (self.purge_timeout if timeout is None else timeout)
            with self._start_condition:
                self._check_mouth_operation(operation)
                while self._mouth_is_busy(user, mouth_id):
                    remaining = deadline - self.clock()
                    if remaining <= 0:
                        operation.deferred = deferred = True
                        return self._deferred_result(user, mouth_id, logout=logout)
                    self._start_condition.wait(remaining)
                    self._check_mouth_operation(operation)
                operation.active = True
            result = self._detach_remove(user, mouth_id, operation)
            return self._detach_result(result)
        finally:
            if not deferred:
                self._mouth_operation_finished(user, mouth_id, operation)

    def _logout_mouth(self, user, mouth, *, retry=False, record=True):
        spec = next(iter(self._login_specs(mouth.id)), None)
        try:
            result, details = login._logout_details(
                self.registry.config, user, mouth.id, runner=mouth.login_runner,
                force=retry or mouth.mouth_kind == 'claude')
            outcome = LogoutOutcome(**details)
            reason = result.get('reason') if result['status'] == 'failed' else None
            code = reason['code'] if reason else None
            status = result['status']
            if (spec is not None and not outcome.attempted and code == codes.LOGOUT_FAILED
                    and not login.resolve_executable(
                        spec, 'claude' if spec['kind'] == 'claude' else 'codex',
                        spec.get('search_paths', ()))):
                outcome = LogoutOutcome(False, 'skipped', None, 'not_available', False)
        except (ConfigError, login.LoginError) as exc:
            if exc.code == codes.MOUTH_NOT_FOUND:
                status, code = 'nothing_to_remove', None
                absent = (spec is not None and
                          not login.location(self.registry.config, user, mouth.id).is_dir())
                outcome = LogoutOutcome(False, 'skipped', None,
                                        'no_home' if absent else 'not_available',
                                        absent and mouth.mouth_kind == 'chatgpt')
            else:
                status, code = 'failed', exc.code
                outcome = LogoutOutcome(False, 'failed', code, None, False)
        except Exception:
            status, code = 'failed', codes.LOGOUT_FAILED
            outcome = LogoutOutcome(False, 'failed', code, None, False)
        if (not retry and mouth.mouth_kind == 'claude' and outcome.outcome == 'failed'
                and outcome.state_before in ('missing', 'logged_out')):
            # dev16 did not run logout for a Claude home whose status was not logged in. The forced run
            # is evidence for `logouts` only; the earlier fields and records stay as they were.
            status, code = 'nothing_to_remove', None
        with self._login_lock:
            # Mouths outside registry.backends keep dev16's records unchanged: evidence goes to the result only.
            if not record:
                pass
            elif outcome.cleared and (retry or status == 'logged_out'):
                self._failed_logouts.discard((user, mouth.id))
            elif code is not None:
                self._failed_logouts.add((user, mouth.id))
        if code is not None:
            self.logger.warning('LLM logout: code=%s mouth=%s user=%s', code, mouth.id, user[:8])
        return status, code, outcome

    def failed_logouts(self) -> tuple[tuple[str, str], ...]:
        """Return a sorted snapshot of process-local external-credential failures."""
        with self._login_lock:
            return tuple(sorted(self._failed_logouts))

    def retry_logout(self, user, mouth_id) -> LogoutRetryResult:
        """Run logout at the same location, including after its home was removed."""
        self._blocking_guard()
        operation = self._reserve_mouth(user, mouth_id)
        created = []
        user_home = None
        try:
            with self._login_lock:
                self._check_mouth_operation(operation)
                operation.active = True
            home = self._call(login.location, self.registry.config, user, mouth_id)
            user_home = home.parent
            # Remove only empty mouth directories created by this retry.
            paths = [home, home / '.config']
            mouth = self._mouth(mouth_id)
            if mouth.mouth_kind == 'claude':
                paths.append(home / '.config' / 'anthropic')
            created = [path for path in paths if not path.exists()]
            self._check_mouth_operation(operation)
            self._call(login.location, self.registry.config, user, mouth_id, create=True)
            self._check_mouth_operation(operation)
            status, code, outcome = self._logout_mouth(user, mouth, retry=True)
        finally:
            for path in reversed(created):
                if user_home is not None and os.path.islink(user_home):
                    break
                try:
                    path.rmdir()
                except OSError:
                    pass
            with self._login_lock:
                # begin_start reserves its marker under this same lock before
                # login.start can create the user directory for another mouth.
                busy = (bool(self._starting.get(user))
                        or any(e.user == user for e in self._login_tokens.values())
                        or bool(self._login_jobs.get(user))
                        or bool(self._user_work.get(user)))
                if not busy and user_home is not None and not os.path.islink(user_home):
                    try:
                        os.rmdir(user_home)
                    except OSError:
                        pass
            self._mouth_operation_finished(user, mouth_id, operation)
        home_result = 'failed' if os.path.lexists(home) else 'absent'
        return self._complete_result(LogoutRetryResult(
            status, code, logouts={mouth_id: outcome}, home=home_result,
            user=user, mouth_id=mouth_id))

    def _stop_home_children(self, user, mouth_id=None):
        # Retain handles after token expiry/cancellation, when _active no longer
        # knows them. Also include direct login.start callers for this home.
        with self._login_lock:
            handles = {key: h for key, h in self._known_login_handles.get(user, {}).items()
                       if mouth_id is None or h.mouth_id == mouth_id}
        root = os.path.realpath(self.registry.login_root) if self.registry.login_root else None
        with login._active_lock:
            for handle in login._active.values():
                config = handle._config
                if (handle.user == user and root is not None
                        and (mouth_id is None or handle.mouth_id == mouth_id)
                        and os.path.realpath(config.get('login_root', '')) == root):
                    handles[id(handle)] = handle
        if handles:
            with self._login_lock:
                self._known_login_handles.setdefault(user, {}).update(handles)
        pending = dict(handles)
        for handle in handles.values():
            try:
                login.cancel(handle)
            except Exception:
                # Repeat cancellation failures were already logged by cancel_user.
                pass
        deadline = self.clock() + _HOME_REMOVAL_CHILD_TIMEOUT
        unverified = False
        while pending:
            for key, handle in tuple(pending.items()):
                result = login.stop_children(handle)
                if result == 'unverified':
                    unverified = True
                    del pending[key]
                elif result == 'gone':
                    del pending[key]
                    with self._login_lock:
                        known = self._known_login_handles.get(user, {})
                        known.pop(key, None)
                        if not known:
                            self._known_login_handles.pop(user, None)
            if not pending or self.clock() >= deadline:
                break
            time.sleep(min(_HOME_REMOVAL_CHILD_POLL_DELAY,
                           max(0, deadline - self.clock())))
        if unverified:
            self.logger.warning('login_removal_children_unverified user=%s', user[:8])
        if pending:
            self.logger.warning('login_removal_children_remaining user=%s', user[:8])

    @staticmethod
    def _folder_names(home, mouth_id):
        """Names of mouth folders about to be removed: the user's subfolders, or the one mouth folder."""
        if mouth_id is not None:
            return (mouth_id,) if home.is_dir() else ()
        try:
            with os.scandir(home) as entries:
                return tuple(e.name for e in entries if e.is_dir(follow_symlinks=False))
        except OSError:
            return ()

    def _remove_login_home(self, user, *, logout, mouth_id=None, operation=None):
        self._check_mouth_operation(operation)
        self._stop_home_children(user, mouth_id)
        self._check_mouth_operation(operation)
        outcomes = {}
        logouts = self._skipped_logouts(mouth_id, requested=logout)

        def result(removed, home):
            return self._complete_result(RemovalResult(
                removed, False, outcomes, mouth_id, logouts=logouts, home=home, user=user))

        # location performs the same user, root, and child-link validation as login.
        try:
            root_value = self.registry.login_root
            if not root_value:
                return result(False, 'failed')
            specs = self._login_specs(mouth_id)
            if not os.path.isabs(root_value):
                raise LoginManagerError(codes.LOGIN_PATH_UNSAFE)
            for spec in specs:
                login.location(self.registry.config, user, spec['id'])
            root = Path(os.path.realpath(root_value))
            home = root / user if mouth_id is None else root / user / mouth_id
            parent = root if mouth_id is None else root / user
            if (home.is_symlink() or (home.exists() and not home.is_dir())
                    or home.resolve().parent != parent):
                raise LoginManagerError(codes.LOGIN_PATH_UNSAFE)
            # Folders of mouths that are no longer in the configuration cannot be logged out here;
            # credentials kept outside the folder (such as a keychain) may remain.
            configured = {m['id'] for m in self.registry.config['mouths'] if m['kind'] in ('claude', 'chatgpt')}
            for name in self._folder_names(home, mouth_id):
                if name not in configured:
                    logouts[name] = LogoutOutcome(False, 'skipped', None, 'not_in_config', False)
            if logout:
                for spec in specs:
                    mouth = self.registry.backends.get(spec['id'])
                    known = mouth is not None
                    if mouth is None:
                        mouth = SimpleNamespace(id=spec['id'], mouth_kind=spec['kind'], login_runner=None)
                    self._check_mouth_operation(operation)
                    _, code, logouts[mouth.id] = self._logout_mouth(user, mouth, record=known)
                    if known:
                        outcomes[mouth.id] = code
            # Recheck after external logout calls. rmtree never follows child links.
            self._check_mouth_operation(operation)
            for spec in specs:
                login.location(self.registry.config, user, spec['id'])
            if (home.is_symlink() or (home.exists() and not home.is_dir())
                    or home.resolve().parent != parent):
                raise LoginManagerError(codes.LOGIN_PATH_UNSAFE)
            existed = os.path.lexists(home)
            for attempt in range(self.removal_attempts):
                self._check_mouth_operation(operation)
                if not os.path.lexists(home):
                    return result(True, 'removed' if existed else 'absent')
                try:
                    shutil.rmtree(home)
                except OSError:
                    # Concurrent child writes can make rmtree raise even ENOENT
                    # while credentials remain. Only absence means success.
                    pass
                if not os.path.lexists(home):
                    return result(True, 'removed' if existed else 'absent')
                if attempt + 1 < self.removal_attempts:
                    time.sleep(self.removal_retry_delay)
            self.logger.warning('login_purge_remove_failed user=%s', user[:8])
            return result(False, 'failed')
        except (OSError, ConfigError, login.LoginError):
            self._check_mouth_operation(operation)
            self.logger.warning('login_purge_remove_failed user=%s', user[:8])
            return result(False, 'failed')

    def release(self, user, retirement, *, deleted):
        """Release only this ownership; repeating its release has no effect."""
        self._call(login.validate_user, user)
        with self._start_condition:
            if (isinstance(retirement, Retirement) and retirement.user == user
                    and retirement in self._released_retirements):
                return
            self._check_retirement(user, retirement)
            del self._retired_users[user]
            self._released_retirements.add(retirement)
            if not deleted:
                self._late_home_removals.pop(retirement, None)
            elif retirement in self._late_home_removals:
                logout, _ = self._late_home_removals[retirement]
                self._late_home_removals[retirement] = (logout, True)
                # Cover both waiting for counted work and the removal itself.
                self._removing[user] = retirement
            removal = self._take_late_home_removal(user, retirement)
            self._start_condition.notify_all()
        if removal is not None:
            self._launch_removal(user, removal)

    def purge(self, user, retirement=None):
        """Drain/remove owned retirement; return its token for the caller's release."""
        self._blocking_guard()
        self._call(login.validate_user, user)
        if retirement is None:
            retirement = self.retire(user)
        self.drain(user, retirement)
        self.remove_home(user, retirement)
        return retirement

    @contextmanager
    def work(self, user, mouth_id, *, closed_code=_DEFAULT_CLOSED_CODE):
        """Count application work; anonymous work passes through uncounted."""
        if user is None:
            yield
            return
        self._call(login.validate_user, user)
        with self._login_lock:
            if user in self._retired_users or user in self._removing:
                raise LoginManagerError(codes.ACCOUNT_DELETING if closed_code is _DEFAULT_CLOSED_CODE else closed_code)
            if (user, mouth_id) in self._detaching:
                raise LoginManagerError(codes.LOGIN_DETACHING if closed_code is _DEFAULT_CLOSED_CODE else closed_code)
            self._user_work.setdefault(user, Counter())[mouth_id] += 1
        try:
            yield
        finally:
            with self._start_condition:
                work = self._user_work[user]
                work[mouth_id] -= 1
                if not work[mouth_id]:
                    del work[mouth_id]
                if not work:
                    del self._user_work[user]
                removal = self._take_late_home_removal(user)
                self._start_condition.notify_all()
            if removal is not None:
                self._launch_removal(user, removal)
