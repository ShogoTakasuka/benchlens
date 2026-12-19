"""
Authentication Router

Provides REST API endpoints for user authentication:
- POST /api/auth/register - Create new user
- POST /api/auth/login - Login and get session cookie
- POST /api/auth/logout - Logout and clear session
- GET /api/auth/me - Get current user info
"""

from fastapi import APIRouter, Depends, HTTPException, Response, Request
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import BaseModel, Field
from sqlalchemy import func, select, delete as sa_delete
from sqlalchemy.exc import IntegrityError
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from hashlib import sha256
from math import ceil
from datetime import datetime, timedelta
from threading import Lock
from time import monotonic
from typing import Literal, Optional
import asyncio
import logging
import re
import secrets
import unicodedata

import llm_registry

from models import User, Session, Profile, LoginDevice, LoginFailure
from database import DatabaseManager, CryptoUtils, find_user, normalize_username

logger = logging.getLogger(__name__)

# Session configuration
SESSION_COOKIE_NAME = "session_id"
# Default lifetime; overridden by Settings.session_expiry_hours via init_auth.
SESSION_EXPIRY_HOURS = 24
SESSION_ACCOUNT_LIMIT = 20

DEVICE_COOKIE_NAME = "login_device"
DEVICE_LIFETIME = timedelta(days=90)
DEVICE_ACCOUNT_LIMIT = 20
DEVICE_BROWSER_LIMIT = 4
LOGIN_FAILURE_LIMIT = 5
LOGIN_FAILURE_WINDOW = timedelta(minutes=1)
LOGIN_FAILURE_CAPACITY = 4096
LOGIN_HASH_CONCURRENCY = 2
LOGIN_HASH_INTERVAL = 0.25
LOGIN_HASH_MAX_WAIT = 4
OWNER_LANE_CONCURRENCY = 2
OWNER_LANE_MAX_WAIT = 15
OWNER_ACCOUNT_LIMIT = 4
RATE_LIMIT_REPLY_DELAY_SECONDS = 1.0
RATE_LIMIT_REPLY_MAX_WAITING = 1000
_rate_limit_replies_waiting = 0
# Cost matches CryptoUtils.hash_password. The dummy check can never authenticate.
DUMMY_PASSWORD_HASH = "$2b$12$5JU/TLrvmKklR7cnihMox.y/t3foPFHlfg1gul2CtWDpouegbTQTu"
DUMMY_DEVICE_HASH = sha256(b"no device").digest()


class LoginHashGate:
    """Pace unrecognized sign-ins within the process, before starting bcrypt."""

    def __init__(self, concurrency, interval, max_wait):
        self.interval = interval
        self.max_wait = max_wait
        self.concurrency = concurrency
        self.executor = ThreadPoolExecutor(max_workers=concurrency, thread_name_prefix="login-hash")
        self.lock = Lock()
        self.queue = deque()
        self.active = 0
        self.next_start = 0

    async def acquire(self):
        deadline = monotonic() + self.max_wait
        ticket = object()
        with self.lock:
            # Even with free workers, each earlier request needs a start slot.
            if max(monotonic(), self.next_start) + len(self.queue) * self.interval > deadline:
                raise _login_wait(self.interval)
            self.queue.append(ticket)
        try:
            while True:
                with self.lock:
                    now = monotonic()
                    if now > deadline:
                        raise _login_wait(self.interval)
                    if self.queue[0] is ticket and self.active < self.concurrency and now >= self.next_start:
                        self.queue.popleft()
                        self.active += 1
                        self.next_start = now + self.interval
                        return
                await asyncio.sleep(min(0.025, max(0, deadline - now)))
        finally:
            with self.lock:
                if ticket in self.queue:
                    self.queue.remove(ticket)

    def release(self):
        with self.lock:
            self.active -= 1


login_hash_gate = LoginHashGate(LOGIN_HASH_CONCURRENCY, LOGIN_HASH_INTERVAL, LOGIN_HASH_MAX_WAIT)
registration_gate = LoginHashGate(LOGIN_HASH_CONCURRENCY, LOGIN_HASH_INTERVAL, LOGIN_HASH_MAX_WAIT)


class OwnerLane:
    """Admit account work in arrival order, with a limit per account."""

    def __init__(self, concurrency, max_wait, per_account):
        self.concurrency = concurrency
        self.max_wait = max_wait
        self.per_account = per_account
        self.executor = ThreadPoolExecutor(max_workers=concurrency, thread_name_prefix="owner-hash")
        self._lock = Lock()
        self._queue = deque()
        self._active = 0
        self._accounts = {}

    @property
    def active(self):
        with self._lock:
            return self._active

    @property
    def accounts(self):
        with self._lock:
            return self._accounts.copy()

    def _wake_next(self):
        if self._queue and self._active < self.concurrency:
            loop, ready = self._queue[0]
            loop.call_soon_threadsafe(ready.set)

    def _remove_account_job(self, account):
        count = self._accounts[account] - 1
        if count:
            self._accounts[account] = count
        else:
            del self._accounts[account]

    async def acquire(self, account):
        deadline = monotonic() + self.max_wait
        ready = asyncio.Event()
        ticket = (asyncio.get_running_loop(), ready)
        with self._lock:
            count = self._accounts.get(account, 0)
            if count >= self.per_account:
                raise _login_wait(LOGIN_HASH_INTERVAL)
            self._accounts[account] = count + 1
            if not self._queue and self._active < self.concurrency:
                self._active += 1
                return
            self._queue.append(ticket)
        admitted = False
        try:
            async with asyncio.timeout(max(0, deadline - monotonic())):
                await ready.wait()
            with self._lock:
                if monotonic() > deadline:
                    raise _login_wait(LOGIN_HASH_INTERVAL)
                self._queue.popleft()
                self._active += 1
                admitted = True
                self._wake_next()
        except asyncio.TimeoutError:
            raise _login_wait(LOGIN_HASH_INTERVAL) from None
        finally:
            if not admitted:
                with self._lock:
                    self._queue.remove(ticket)
                    self._remove_account_job(account)
                    self._wake_next()

    def release(self, account):
        with self._lock:
            self._active -= 1
            self._remove_account_job(account)
            self._wake_next()


owner_lane = OwnerLane(OWNER_LANE_CONCURRENCY, OWNER_LANE_MAX_WAIT, OWNER_ACCOUNT_LIMIT)


async def _wait_for_rate_limit_reply():
    global _rate_limit_replies_waiting
    if _rate_limit_replies_waiting >= RATE_LIMIT_REPLY_MAX_WAITING:
        return
    _rate_limit_replies_waiting += 1
    try:
        await asyncio.sleep(RATE_LIMIT_REPLY_DELAY_SECONDS)
    finally:
        _rate_limit_replies_waiting -= 1


class AccountRoute(APIRoute):
    """Keep submitted credentials out of validation responses."""

    def get_route_handler(self):
        handle = super().get_route_handler()

        async def without_input(request):
            try:
                return await handle(request)
            except HTTPException as exc:
                path = request.url.path
                if (exc.status_code == 429 and path.startswith("/api/auth/")) or (
                    path == "/api/auth/register"
                    and exc.status_code == 400
                    and isinstance(exc.detail, dict)
                    and exc.detail.get("code") == "duplicate_user"
                ):
                    # The handler has already released its gate slots and DB sessions.
                    await _wait_for_rate_limit_reply()
                raise
            except RequestValidationError as exc:
                detail = [
                    {key: error[key] for key in ("loc", "msg", "type")} for error in exc.errors()[:20]
                ]
                raise HTTPException(status_code=422, detail=detail) from None
            except IntegrityError as exc:
                if str(exc.orig) == "UNIQUE constraint failed: users.username":
                    if request.url.path == "/api/auth/register":
                        await _wait_for_rate_limit_reply()
                    raise account_error(400, "duplicate_user") from None
                raise

        return without_input


router = APIRouter(prefix="/api/auth", tags=["authentication"], route_class=AccountRoute)

# These will be set by main.py
db_manager: DatabaseManager = None
crypto_utils: CryptoUtils = None

# Secure attribute of the session cookie (see Settings.session_cookie_secure).
cookie_secure: bool = True


@dataclass(frozen=True)
class RegistrationSettings:
    self_register: bool = True
    admin_validate: bool = True
    admins_create_users: bool = True
    max_pending_users: int = 100


registration_settings = RegistrationSettings()

ACCOUNT_MESSAGES = {
    "pending": (
        "Waiting for an administrator to approve your account.",
        "管理する人の確認を待っています。",
    ),
    "disabled": (
        "This account has been disabled. Contact an administrator.",
        "このアカウントは使えなくなっています。管理する人に連絡してください。",
    ),
    "registration_closed": (
        "Self-registration is disabled.",
        "自分でアカウントを作ることはできません。",
    ),
    "creation_closed": (
        "Administrators cannot create accounts with the current settings.",
        "現在の設定では管理する人はアカウントを作れません。",
    ),
    "last_admin": (
        "At least one active administrator must remain.",
        "使える管理する人を少なくとも1人残してください。",
    ),
    "password_required": (
        "Set your password before continuing.",
        "続ける前に自分のパスワードを設定してください。",
    ),
    "admin_required": (
        "Administrator access is required.",
        "管理する人だけが使えます。",
    ),
    "invalid_action": (
        "This action is unavailable for this account.",
        "このアカウントにはこの操作を使えません。",
    ),
    "invalid_credentials": ("Invalid username or password.", "ユーザー名またはパスワードが正しくありません。"),
    "invalid_input": (
        "Use a username without surrounding spaces or invisible characters.",
        "ユーザー名の前後に空白を入れず、見えない文字を使わないでください。",
    ),
    "retry_later": ("Too many login attempts. Try again shortly.", "ログインの試行回数が多すぎます。少し待ってからやり直してください。"),
    "cross_site": (
        "Request refused. Use the BenchLens URL and configure the reverse proxy to forward the original Host, including its port. With SESSION_COOKIE_SECURE=true, use https except on localhost or a loopback address.",
        "要求を拒否しました。BenchLens の URL を使い、リバースプロキシで元の Host をポート番号ごと転送してください。SESSION_COOKIE_SECURE=true の場合は localhost とループバックアドレスを除き https で開いてください。",
    ),
    "reset_failed": (
        "Password reset could not finish. Try again to complete the cleanup.",
        "パスワードの再設定を完了できませんでした。後片付けを完了するため、もう一度やり直してください。",
    ),
    "missing_user": ("User not found.", "利用者が見つかりません。"),
    "duplicate_user": ("Username already exists.", "このユーザー名はすでに使われています。"),
}

ACCOUNT_MESSAGE_VARIANTS = {
    "password_too_short": ("Use at least 12 characters.", "12文字以上にしてください。"),
    "password_too_many_chars": ("Use at most 100 characters.", "100文字以内にしてください。"),
    "password_too_many_bytes": ("Use at most 72 UTF-8 bytes.", "UTF-8 で72バイト以内にしてください。"),
    "invalid_password_encoding": ("Use valid Unicode characters.", "有効な Unicode 文字を使ってください。"),
    "registration_limit": (
        "The pending registration limit has been reached. Try again after an administrator reviews pending registrations.",
        "確認待ちの登録が上限に達しました。管理する人が確認待ちの登録に対応した後で、もう一度お試しください。",
    ),
}


def account_error(status_code, key, *, message=None):
    en, ja = ACCOUNT_MESSAGE_VARIANTS[message] if message else ACCOUNT_MESSAGES[key]
    return HTTPException(status_code=status_code, detail={"code": key, "en": en, "ja": ja})


def init_auth(
    manager: DatabaseManager,
    crypto: CryptoUtils,
    secure_cookie: bool = True,
    session_expiry_hours: int = 24,
    registration: RegistrationSettings = RegistrationSettings(),
):
    """Initialize auth router with database, crypto utilities and settings."""
    global db_manager, crypto_utils, cookie_secure, SESSION_EXPIRY_HOURS, registration_settings
    db_manager = manager
    crypto_utils = crypto
    cookie_secure = secure_cookie
    SESSION_EXPIRY_HOURS = session_expiry_hours
    registration_settings = registration


# --- Request/Response Models ---

class RegisterRequest(BaseModel):
    """User registration request."""
    username: str = Field(..., min_length=3, max_length=50)
    password: str


class LoginRequest(BaseModel):
    """User login request."""
    username: str = Field(..., max_length=255)
    password: str = Field(..., max_length=100)


class UserResponse(BaseModel):
    """User information response."""
    id: int
    username: str
    created_at: Optional[str]


    role: Literal["admin", "user"]
    status: Literal["pending", "active", "disabled"]
    password_setup_required: bool
    password_reset_pending: bool


class AccountResponse(UserResponse):
    pending_count: int = 0


class MessageResponse(BaseModel):
    """Generic message response."""
    message: str


# --- Helper Functions ---

def _user_response(user):
    return UserResponse(
        id=user.id,
        username=user.username,
        created_at=user.created_at.isoformat() if user.created_at is not None else None,
        role=user.role,
        status=user.status,
        password_setup_required=not user.password_hash,
        password_reset_pending=user.password_reset_pending,
    )


def _new_username(username):
    # Include default-ignorable combining marks and fillers outside Cc/Cf.
    if username != username.strip() or any(
        unicodedata.category(char) in {"Cc", "Cf", "Cs"}
        or ord(char) in {0x034F, 0x115F, 0x1160, 0x17B4, 0x17B5, 0x2065, 0x3164, 0xFFA0}
        or 0x180B <= ord(char) <= 0x180F
        or 0xFE00 <= ord(char) <= 0xFE0F
        or 0xFFF0 <= ord(char) <= 0xFFF8
        or 0xE0000 <= ord(char) <= 0xE0FFF
        for char in username
    ):
        raise account_error(400, "invalid_input")
    return normalize_username(username)


async def _check_username_available(db, normalized, *, except_user=None):
    if await db.scalar(select(User.id).where(
        User.username_normalized == normalized, User.id != except_user,
    ).limit(1)) is not None:
        raise account_error(400, "duplicate_user")


def _check_new_password(password):
    if len(password) < 12:
        raise account_error(400, "invalid_input", message="password_too_short")
    if len(password) > 100:
        raise account_error(400, "invalid_input", message="password_too_many_chars")
    try:
        size = len(password.encode())
    except UnicodeEncodeError:
        raise account_error(400, "invalid_input", message="invalid_password_encoding") from None
    if size > 72:
        raise account_error(400, "invalid_input", message="password_too_many_bytes")


async def _session_account(db, request):
    token = request.cookies.get(SESSION_COOKIE_NAME)
    if token:
        result = await db.execute(
            select(User, Session).join(Session, Session.user_id == User.id)
            .where(Session.token_hash == CryptoUtils.hash_session_token(token), User.status == "active")
        )
        row = result.one_or_none()
        if row is not None and not row.Session.is_expired():
            return row
    return None


async def get_current_session(request: Request) -> Optional[Session]:
    """Return only a session with full access."""
    async with db_manager.get_session() as db:
        row = await _session_account(db, request)
        return row.Session if row is not None and row.User.password_hash else None


def _authenticated_account(row, *, allow_setup=False):
    if row is None:
        raise HTTPException(status_code=401, detail="Authentication required")
    if not allow_setup and not row.User.password_hash:
        raise account_error(403, "password_required")
    return row.User


async def require_auth(request: Request) -> User:
    async with db_manager.get_session() as db:
        return _authenticated_account(await _session_account(db, request))


def _check_admin(user):
    if user.role != "admin":
        raise account_error(403, "admin_required")


async def _require_admin(request: Request):
    _check_admin(await require_auth(request))


admin_router = APIRouter(
    prefix="/api/admin/users", tags=["user management"], dependencies=[Depends(_require_admin)],
    route_class=AccountRoute,
)


async def _admin_account(db, request):
    user = _authenticated_account(await _session_account(db, request))
    _check_admin(user)
    return user


# --- Endpoints ---

class RegistrationResponse(MessageResponse):
    status: Literal["active", "pending"]


async def _require_self_registration():
    if not registration_settings.self_register:
        raise account_error(403, "registration_closed")


async def _pending_count(db):
    return await db.scalar(select(func.count()).select_from(User).where(User.status == "pending"))


async def _check_pending_limit(db):
    if registration_settings.admin_validate and await _pending_count(db) >= registration_settings.max_pending_users:
        raise account_error(429, "retry_later", message="registration_limit")


async def _hash_password(executor, password):
    return await asyncio.get_running_loop().run_in_executor(executor, crypto_utils.hash_password, password)


async def _hash_registration(gate, password):
    try:
        return await _hash_password(gate.executor, password)
    finally:
        gate.release()


@router.post("/register", response_model=RegistrationResponse, dependencies=[Depends(_require_self_registration)])
async def register(data: RegisterRequest):
    normalized = _new_username(data.username)
    _check_new_password(data.password)
    async with db_manager.get_session() as db:
        await _check_pending_limit(db)
        await _check_username_available(db, normalized)
    gate = registration_gate
    await gate.acquire()
    password_hash = await _finish_account_change(_hash_registration(gate, data.password))
    async with db_manager.get_session(write=True) as db:
        await _check_pending_limit(db)
        await _check_username_available(db, normalized)
        first = await db.scalar(select(User.id).limit(1)) is None
        status = "active" if first or not registration_settings.admin_validate else "pending"
        user = User(
            username=data.username, username_normalized=normalized, password_hash=password_hash, public_id=secrets.token_hex(16),
            role="admin" if first else "user", status=status,
        )
        db.add(user)
    logger.info("account_registered user=%s", user.public_id[:8])
    return RegistrationResponse(message="Registration successful", status=status)


def _device_tokens(request):
    cookie = request.cookies.get(DEVICE_COOKIE_NAME, "")
    if len(cookie) > DEVICE_BROWSER_LIMIT * 65 - 1:
        return []
    return [token for token in cookie.split(".") if re.fullmatch(r"[0-9a-f]{64}", token)]


async def _known_login_device(db, tokens, user_id, now):
    hashes = [CryptoUtils.hash_session_token(token) for token in tokens]
    return await db.scalar(select(LoginDevice.token_hash).where(
        LoginDevice.token_hash.in_(hashes or [DUMMY_DEVICE_HASH]),
        LoginDevice.user_id == user_id,
        LoginDevice.expires_at > now,
    ).order_by(LoginDevice.expires_at.desc(), LoginDevice.token_hash).limit(1))


async def _issue_login_device(db, user_id, now, tokens):
    await db.execute(sa_delete(LoginDevice).where(LoginDevice.expires_at <= now))
    excess = select(LoginDevice.token_hash).where(LoginDevice.user_id == user_id).order_by(
        LoginDevice.expires_at.desc(), LoginDevice.token_hash,
    ).offset(DEVICE_ACCOUNT_LIMIT - 1)
    await db.execute(sa_delete(LoginDevice).where(LoginDevice.token_hash.in_(excess)))
    by_hash = {CryptoUtils.hash_session_token(token): token for token in tokens}
    live = set()
    if by_hash:
        live = set(await db.scalars(select(LoginDevice.token_hash).where(LoginDevice.token_hash.in_(by_hash))))
    token = crypto_utils.generate_session_token()
    db.add(LoginDevice(
        token_hash=CryptoUtils.hash_session_token(token), user_id=user_id,
        expires_at=now + DEVICE_LIFETIME,
    ))
    return [old_token for digest, old_token in by_hash.items() if digest in live] + [token]


def _set_device_cookie(response, tokens):
    response.set_cookie(
        key=DEVICE_COOKIE_NAME, value=".".join(tokens[-DEVICE_BROWSER_LIMIT:]),
        httponly=True, secure=cookie_secure, samesite="strict",
        max_age=int(DEVICE_LIFETIME.total_seconds()), path="/",
    )


def _login_wait(seconds):
    error = account_error(429, "retry_later")
    error.headers = {"Retry-After": str(max(1, ceil(seconds)))}
    return error


@dataclass(frozen=True)
class LoginAttempt:
    user: User | None
    credential: str | None
    device_hash: bytes | None
    key: bytes
    reserved_until: datetime | None = None
    waiting_until: datetime | None = None


def _session_budget(session):
    return b"session:" + session.token_hash


def _failure_key(budget):
    marker = b"\x02" if budget.startswith((b"device:", b"session:")) else b"\x01"
    return marker + sha256(budget).digest()[:31]


def _check_attempt_wait(expires_at):
    if expires_at is not None:
        raise _login_wait((expires_at - datetime.utcnow()).total_seconds())


async def _check_password_attempt(db, now, budget):
    expires_at = await db.scalar(select(LoginFailure.expires_at).where(
        LoginFailure.key == _failure_key(budget),
        LoginFailure.count >= LOGIN_FAILURE_LIMIT,
        LoginFailure.expires_at > now,
    ))
    _check_attempt_wait(expires_at)


async def _reserve_password_attempt(db, now, user, credential, device_hash, budget):
    key = _failure_key(budget)
    await db.execute(sa_delete(LoginFailure).where(LoginFailure.expires_at <= now))
    failure = await db.get(LoginFailure, key)
    if failure is not None:
        if failure.count >= LOGIN_FAILURE_LIMIT:
            return LoginAttempt(user, credential, device_hash, key, waiting_until=failure.expires_at)
        failure.count += 1
    else:
        marker = key[:1]
        frame = LoginFailure.key.between(marker + b"\x00" * 31, marker + b"\xff" * 31)
        if await db.scalar(select(func.count()).select_from(LoginFailure).where(frame)) >= LOGIN_FAILURE_CAPACITY:
            if marker == b"\x01":
                # The anonymous gate still paces attempts at capacity.
                return LoginAttempt(user, credential, device_hash, key)
            earliest = select(LoginFailure.key).where(frame).order_by(
                LoginFailure.expires_at, LoginFailure.key,
            ).limit(1).scalar_subquery()
            await db.execute(sa_delete(LoginFailure).where(LoginFailure.key == earliest))
        failure = LoginFailure(key=key, count=1, expires_at=now + LOGIN_FAILURE_WINDOW)
        db.add(failure)
    return LoginAttempt(user, credential, device_hash, key, reserved_until=failure.expires_at if failure else None)


async def _clear_password_attempt(db, attempt, *, private):
    if attempt.reserved_until is not None:
        failure = await db.get(LoginFailure, attempt.key)
        if failure is not None and failure.expires_at == attempt.reserved_until:
            if private or failure.count == 1:
                await db.delete(failure)
            else:
                failure.count -= 1


async def _reserve_login_attempt(username, request):
    async with db_manager.get_session(write=True) as db:
        now = datetime.utcnow()
        user = await find_user(db, username)
        if user is not None:
            row = await _session_account(db, request)
            if row is not None and row.User.id == user.id and user.password_hash:
                budget = _session_budget(row.Session)
            else:
                budget = b"account:" + user.public_id.encode()
        else:
            budget = b"name:" + normalize_username(username).encode()
        return await _reserve_password_attempt(db, now, user, _login_credential(user, now), None, budget)


async def _verify_gated_login(gate, data, request):
    try:
        attempt = await _reserve_login_attempt(data.username, request)
        correct = await asyncio.get_running_loop().run_in_executor(
            gate.executor, crypto_utils.verify_password, data.password, attempt.credential or DUMMY_PASSWORD_HASH,
        )
        return attempt, correct
    finally:
        gate.release()


async def _run_owner_work(lane, account, work, *args):
    try:
        return await work(lane.executor, *args)
    finally:
        lane.release(account)


async def _verify_owner_login(executor, account, tokens, data):
    async with db_manager.get_session(write=True) as db:
        now = datetime.utcnow()
        user = await find_user(db, data.username)
        if user is None or user.id != account:
            return None
        device_hash = await _known_login_device(db, tokens, account, now)
        if device_hash is None:
            return None
        attempt = await _reserve_password_attempt(
            db, now, user, _login_credential(user, now), device_hash, b"device:" + device_hash,
        )
        _check_attempt_wait(attempt.waiting_until)
    correct = await asyncio.get_running_loop().run_in_executor(
        executor, crypto_utils.verify_password, data.password, attempt.credential or DUMMY_PASSWORD_HASH,
    )
    return attempt, correct


async def _try_owner_login(tokens, data):
    async with db_manager.get_session() as db:
        now = datetime.utcnow()
        user = await find_user(db, data.username)
        device_hash = await _known_login_device(db, tokens, user.id if user else 0, now)
        if device_hash is None:
            return None
        await _check_password_attempt(db, now, b"device:" + device_hash)
    lane = owner_lane
    await lane.acquire(user.id)
    return await _finish_account_change(_run_owner_work(lane, user.id, _verify_owner_login, user.id, tokens, data))


@router.post("/login", response_model=UserResponse)
async def login(data: LoginRequest, request: Request, response: Response):
    """Authenticate with a password or consume a one-time passphrase."""
    # Accounts created before the A22 rules keep their names, so do not check them here.
    if not data.username:
        raise account_error(400, "invalid_input")
    try:
        data.username.encode()
        data.password.encode()
    except UnicodeEncodeError:
        raise account_error(400, "invalid_input", message="invalid_password_encoding") from None

    tokens = _device_tokens(request)
    verified = await _try_owner_login(tokens, data) if tokens else None
    if verified is None:
        gate = login_hash_gate
        await gate.acquire()
        # Keep the slot until bcrypt finishes even if the request disappears.
        attempt, correct = await _finish_account_change(_verify_gated_login(gate, data, request))
    else:
        attempt, correct = verified
    correct = correct and attempt.credential is not None
    if not correct or attempt.user.password_hash:
        _check_attempt_wait(attempt.waiting_until)
    if not correct:
        raise account_error(401, "invalid_credentials")

    new_device_tokens = None
    async with db_manager.get_session(write=True, continuation=True) as db:
        now = datetime.utcnow()
        user = await find_user(db, data.username)
        if user is None or user.public_id != attempt.user.public_id or _login_credential(user, now) != attempt.credential:
            raise account_error(401, "invalid_credentials")
        # A new device can only remove its own reservation from a shared budget.
        await _clear_password_attempt(db, attempt, private=attempt.device_hash is not None)
        if user.status == "active":
            if not user.password_hash:
                user.passphrase_hash = None
                user.passphrase_expires_at = None

            await db.execute(sa_delete(Session).where(Session.user_id == user.id, Session.expires_at < now))
            token = crypto_utils.generate_session_token()
            session = Session(
                user_id=user.id, token_hash=CryptoUtils.hash_session_token(token),
                expires_at=now + timedelta(hours=SESSION_EXPIRY_HOURS),
            )
            db.add(session)
            await db.flush()
            excess = select(Session.id).where(
                Session.user_id == user.id, Session.id != session.id,
            ).order_by(Session.expires_at.desc(), Session.id.desc()).offset(SESSION_ACCOUNT_LIMIT - 1)
            await db.execute(sa_delete(Session).where(Session.id.in_(excess)))
            if user.password_hash and attempt.device_hash is None:
                new_device_tokens = await _issue_login_device(db, user.id, now, tokens)

    if user.status != "active":
        raise account_error(403, user.status)
    if new_device_tokens is not None:
        _set_device_cookie(response, new_device_tokens)
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        httponly=True,
        secure=cookie_secure,
        samesite="strict",
        max_age=SESSION_EXPIRY_HOURS * 3600,
        path="/",
    )
    logger.info("account_login user=%s", user.public_id[:8])
    return _user_response(user)


def _login_credential(user, now):
    if user is None or user.password_reset_pending:
        return None
    if user.password_hash:
        return user.password_hash
    if user.passphrase_expires_at and now < user.passphrase_expires_at:
        return user.passphrase_hash
    return None


@router.post("/logout", response_model=MessageResponse)
async def logout(request: Request, response: Response):
    """
    Logout and clear session.
    
    Removes the session from database and clears the cookie.
    """
    session_token = request.cookies.get(SESSION_COOKIE_NAME)
    
    if session_token:
        async with db_manager.get_session() as db:
            await db.execute(sa_delete(Session).where(
                Session.token_hash == CryptoUtils.hash_session_token(session_token),
            ))
    
    # Clear cookie
    response.delete_cookie(
        key=SESSION_COOKIE_NAME,
        path="/",
        httponly=True,
        secure=cookie_secure,
        samesite="strict"
    )
    
    logger.info("User logged out")
    return MessageResponse(message="Logged out successfully")


@router.get("/me", response_model=AccountResponse)
async def get_me(request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    async with db_manager.get_session() as db:
        user = _authenticated_account(await _session_account(db, request), allow_setup=True)
        pending_count = await _pending_count(db) if user.role == "admin" else 0
    return AccountResponse(**_user_response(user).model_dump(), pending_count=pending_count)


class SetPasswordRequest(BaseModel):
    password: str


@router.post("/password", response_model=UserResponse)
async def set_initial_password(data: SetPasswordRequest, request: Request):
    _check_new_password(data.password)
    async with db_manager.get_session() as db:
        user = _authenticated_account(await _session_account(db, request), allow_setup=True)
        if user.password_hash:
            raise account_error(409, "invalid_action")
    lane = owner_lane
    await lane.acquire(user.id)
    password_hash = await _finish_account_change(_run_owner_work(lane, user.id, _hash_password, data.password))
    async with db_manager.get_session(write=True) as db:
        row = await _session_account(db, request)
        user = _authenticated_account(row, allow_setup=True)
        if user.password_hash:
            raise account_error(409, "invalid_action")
        user.password_hash = password_hash
        return _user_response(user)


class UpdateUserRequest(BaseModel):
    """User update request."""
    username: Optional[str] = Field(None, min_length=3, max_length=50)
    password: Optional[str] = None
    current_password: str = Field(..., max_length=100, description="Current password for verification")


async def _verify_current_password(request, password, *, new_password=None):
    async with db_manager.get_session() as db:
        row = await _session_account(db, request)
        user = _authenticated_account(row)
        if new_password is not None:
            _check_new_password(new_password)
        await _check_password_attempt(db, datetime.utcnow(), _session_budget(row.Session))
    lane = owner_lane
    await lane.acquire(user.id)
    return await _finish_account_change(
        _run_owner_work(lane, user.id, _verify_owner_password, request, password, new_password)
    )


async def _verify_owner_password(executor, request, password, new_password):
    async with db_manager.get_session(write=True) as db:
        row = await _session_account(db, request)
        user = _authenticated_account(row)
        # The caller chooses which device cookie to send, so count against the session.
        attempt = await _reserve_password_attempt(
            db, datetime.utcnow(), user, user.password_hash, None, _session_budget(row.Session),
        )
        _check_attempt_wait(attempt.waiting_until)
    correct = await asyncio.get_running_loop().run_in_executor(
        executor, crypto_utils.verify_password, password, attempt.credential,
    )
    if not correct:
        return None, None
    async with db_manager.get_session(write=True, continuation=True) as db:
        await _clear_password_attempt(db, attempt, private=True)
    password_hash = await _hash_password(executor, new_password) if new_password is not None else None
    return attempt.credential, password_hash


@router.patch("/me", response_model=UserResponse)
async def update_me(data: UpdateUserRequest, request: Request):
    """
    Update current user's username or password.
    
    Requires current password for verification.
    """
    credential, password_hash = await _verify_current_password(
        request, data.current_password, new_password=data.password,
    )
    if credential is None:
        raise account_error(401, "invalid_credentials")
    async with db_manager.get_session(write=True, continuation=True) as db:
        row = await _session_account(db, request)
        db_user = _authenticated_account(row)
        _check_account_change_available(db_user)
        if db_user.password_hash != credential:
            raise account_error(401, "invalid_credentials")

        if data.username is not None and data.username != db_user.username:
            normalized = _new_username(data.username)
            await _check_username_available(db, normalized, except_user=db_user.id)
            db_user.username = data.username
            db_user.username_normalized = normalized

        # Update password if provided
        if password_hash:
            db_user.password_hash = password_hash
            # A new password must end every other login of this account (a
            # stolen cookie, a shared device); only the session making this
            # request stays valid, in the same transaction as the change.
            await db.execute(
                sa_delete(Session).where(Session.user_id == db_user.id, Session.id != row.Session.id)
            )
            now = datetime.utcnow()
            keep = await _known_login_device(db, _device_tokens(request), db_user.id, now)
            await db.execute(sa_delete(LoginDevice).where(
                LoginDevice.user_id == db_user.id, LoginDevice.token_hash != keep,
            ))

    logger.info("account_updated user=%s", db_user.public_id[:8])
    return _user_response(db_user)


class DeleteUserRequest(BaseModel):
    """User deletion request."""
    password: str = Field(..., max_length=100, description="Password for verification")


@router.delete("/me", response_model=MessageResponse)
async def delete_me(data: DeleteUserRequest, request: Request, response: Response):
    """
    Delete current user account.
    
    Requires password for verification. This will also delete all profiles and sessions.
    """
    await _delete_account(request, password=data.password)

    response.delete_cookie(
        key=SESSION_COOKIE_NAME,
        path="/",
        httponly=True,
        secure=cookie_secure,
        samesite="strict",
    )
    return MessageResponse(message="Account deleted successfully")


async def _finish_account_change(operation):
    task = asyncio.create_task(operation)
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        task.add_done_callback(lambda done: None if done.cancelled() else done.exception())
        raise


async def _protect_last_admin(db, user):
    if user.role == "admin" and user.status == "active" and user.password_hash and not user.password_reset_pending:
        another = await db.scalar(select(User.id).where(
            User.role == "admin", User.status == "active", User.id != user.id,
            User.password_hash != "", User.password_reset_pending.is_(False),
        ).limit(1))
        if another is None:
            raise account_error(409, "last_admin")


async def _target_user(db, user_id):
    user = await db.get(User, user_id)
    if user is None:
        raise account_error(404, "missing_user")
    return user


def _check_account_change_available(user):
    if user.password_reset_pending or llm_registry.user_change_in_progress(user.public_id):
        raise account_error(409, "invalid_action")


async def _deletion_target(db, request, user_id, credential):
    if user_id is None:
        user = _authenticated_account(await _session_account(db, request))
        if user.password_hash != credential:
            raise HTTPException(status_code=401, detail="Password is incorrect")
    else:
        await _admin_account(db, request)
        user = await _target_user(db, user_id)
        if user.status != "pending" or user.password_reset_pending:
            raise account_error(409, "invalid_action")
    await _protect_last_admin(db, user)
    return user


async def _delete_account(request, *, user_id=None, password=None):
    credential = None
    if user_id is None:
        try:
            credential, _ = await _verify_current_password(request, password)
        except HTTPException:
            raise
        except Exception:
            logger.error("account_delete_failed user=-")
            raise HTTPException(status_code=500, detail="Account deletion failed") from None
        if credential is None:
            raise HTTPException(status_code=401, detail="Password is incorrect")
    await _finish_account_change(_delete_verified_account(request, user_id, credential))


async def _delete_verified_account(request, user_id, credential):
    public_id = None
    try:
        # Self-deletion has already settled the current-password attempt.
        async with db_manager.get_session(write=True, continuation=credential is not None) as db:
            user = await _deletion_target(db, request, user_id, credential)
            llm_registry.begin_user_deletion(user.public_id)
            public_id = user.public_id
            user_id = user.id
            previous_status = user.status
            # Reserve the deletion before cleanup so other writes see this
            # account as inactive, including when counting active admins.
            user.status = "disabled"

        try:
            await asyncio.to_thread(llm_registry.purge_user, public_id)
            async with db_manager.get_session(write=True, continuation=True) as db:
                await db.execute(sa_delete(Session).where(Session.user_id == user_id))
                await db.execute(sa_delete(Profile).where(Profile.user_id == user_id))
                await db.execute(sa_delete(User).where(User.id == user_id))
        except Exception:
            async with db_manager.get_session(write=True, continuation=True) as db:
                user = await db.get(User, user_id)
                if user is not None:
                    user.status = previous_status
            raise

        logger.info("account_deleted user=%s", public_id[:8])
    except (HTTPException, llm_registry.LLMError):
        raise
    except Exception:
        logger.error("account_delete_failed user=%s", public_id[:8] if public_id else "-")
        raise HTTPException(status_code=500, detail="Account deletion failed") from None
    finally:
        if public_id is not None:
            llm_registry.end_user_deletion(public_id)


class UserListResponse(BaseModel):
    users: list[UserResponse]
    admins_create_users: bool
    pending_limit_reached: bool


@admin_router.get("", response_model=UserListResponse)
async def list_users(request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    async with db_manager.get_session() as db:
        await _admin_account(db, request)
        users = (await db.scalars(select(User).order_by(User.id))).all()
        return UserListResponse(
            users=[_user_response(user) for user in users],
            admins_create_users=registration_settings.admins_create_users,
            pending_limit_reached=registration_settings.admin_validate
            and sum(user.status == "pending" for user in users) >= registration_settings.max_pending_users,
        )


class CreateUserRequest(BaseModel):
    username: str = Field(..., min_length=3, max_length=50)


class PassphraseResponse(BaseModel):
    user: UserResponse
    passphrase: str


async def _prepare_passphrase():
    passphrase = secrets.token_urlsafe(24)
    return passphrase, await asyncio.to_thread(crypto_utils.hash_password, passphrase)


def _issue_passphrase(user, passphrase, passphrase_hash):
    user.passphrase_hash = passphrase_hash
    user.passphrase_expires_at = datetime.utcnow() + timedelta(hours=24)
    return PassphraseResponse(user=_user_response(user), passphrase=passphrase)


async def _require_admin_creation():
    if not registration_settings.admins_create_users:
        raise account_error(403, "creation_closed")


@admin_router.post("", response_model=PassphraseResponse, status_code=201,
                   dependencies=[Depends(_require_admin_creation)])
async def create_user(data: CreateUserRequest, request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    normalized = _new_username(data.username)
    passphrase, passphrase_hash = await _prepare_passphrase()
    async with db_manager.get_session(write=True) as db:
        await _admin_account(db, request)
        await _check_username_available(db, normalized)
        user = User(username=data.username, username_normalized=normalized, password_hash="", public_id=secrets.token_hex(16))
        db.add(user)
        await db.flush()
        return _issue_passphrase(user, passphrase, passphrase_hash)


@admin_router.post("/{user_id}/passphrase", response_model=PassphraseResponse)
async def reissue_passphrase(user_id: int, request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    passphrase, passphrase_hash = await _prepare_passphrase()
    async with db_manager.get_session(write=True) as db:
        await _admin_account(db, request)
        user = await _target_user(db, user_id)
        _check_account_change_available(user)
        if user.password_hash or user.status != "active":
            raise account_error(409, "invalid_action")
        await db.execute(sa_delete(Session).where(Session.user_id == user.id))
        return _issue_passphrase(user, passphrase, passphrase_hash)


@admin_router.post("/{user_id}/reset-password", response_model=PassphraseResponse)
async def reset_user_password(user_id: int, request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    return await _finish_account_change(reset_password(user_id=user_id, request=request))


async def reset_password(*, user_id=None, request=None, username=None):
    """Revoke access first, then issue a passphrase only after external cleanup."""
    passphrase, passphrase_hash = await _prepare_passphrase()
    public_id = None
    actor = "server_operator"
    try:
        async with db_manager.get_session(write=True) as db:
            if request is None:
                # The operator must identify the exact stored account, even
                # when the upgrade uncovered a normalized-name collision.
                user = await find_user(db, username, exact_only=True)
                if user is None:
                    raise account_error(404, "missing_user")
            else:
                admin = await _admin_account(db, request)
                user = await _target_user(db, user_id)
                actor = admin.public_id[:8]
                if (admin.id == user.id or user.status != "active"
                        or not (user.password_hash or user.password_reset_pending)):
                    raise account_error(409, "invalid_action")
            if llm_registry.user_change_in_progress(user.public_id):
                raise account_error(409, "invalid_action")
            llm_registry.begin_user_deletion(user.public_id)
            public_id = user.public_id
            user_id = user.id
            # Persist a retryable reservation. The account cannot use a
            # password or get a passphrase while external credentials remain.
            user.password_reset_pending = True
            user.password_hash = ""
            user.passphrase_hash = None
            user.passphrase_expires_at = None
            await db.execute(sa_delete(Session).where(Session.user_id == user_id))
            await db.execute(sa_delete(LoginDevice).where(LoginDevice.user_id == user_id))
            await db.execute(sa_delete(Profile).where(Profile.user_id == user_id))

        await asyncio.to_thread(llm_registry.purge_user, public_id)

        async with db_manager.get_session(write=True, continuation=True) as db:
            user = await db.get(User, user_id)
            user.password_reset_pending = False
            if request is None:
                user.role = "admin"
                user.status = "active"
            result = _issue_passphrase(user, passphrase, passphrase_hash)
        logger.info("account_password_reset actor=%s user=%s", actor, public_id[:8])
        return result
    except HTTPException:
        raise
    except Exception:
        logger.error("account_password_reset_failed actor=%s user=%s", actor, public_id[:8] if public_id else "-")
        raise account_error(500, "reset_failed") from None
    finally:
        if public_id is not None:
            llm_registry.end_user_deletion(public_id)


@admin_router.post("/{user_id}/reject", status_code=204)
async def reject_user(user_id: int, request: Request):
    await _delete_account(request, user_id=user_id)


AccountAction = Literal["approve", "disable", "enable", "make-admin", "make-user"]
STATUS_TRANSITIONS = {
    "approve": ("pending", "active"),
    "disable": ("active", "disabled"),
    "enable": ("disabled", "active"),
}


@admin_router.post("/{user_id}/{action}", response_model=UserResponse)
async def update_managed_user(user_id: int, action: AccountAction, request: Request):
    return await _finish_account_change(_update_managed_user(user_id, action, request))


async def _update_managed_user(user_id, action, request):
    public_id = None
    try:
        async with db_manager.get_session(write=True) as db:
            await _admin_account(db, request)
            user = await _target_user(db, user_id)
            _check_account_change_available(user)
            if action in ("disable", "make-user"):
                await _protect_last_admin(db, user)
            if action in STATUS_TRANSITIONS:
                previous, target = STATUS_TRANSITIONS[action]
                if user.status != previous:
                    raise account_error(409, "invalid_action")
                user.status = target
            else:
                if user.status != "active" or not user.password_hash:
                    raise account_error(409, "invalid_action")
                user.role = "admin" if action == "make-admin" else "user"
            if action == "disable":
                llm_registry.begin_user_deletion(user.public_id)
                public_id = user.public_id
                await db.execute(sa_delete(Session).where(Session.user_id == user.id))
        if public_id is not None:
            await asyncio.to_thread(llm_registry.drain_user, public_id, cancel_requests=True)
        return _user_response(user)
    finally:
        if public_id is not None:
            llm_registry.end_user_deletion(public_id)
