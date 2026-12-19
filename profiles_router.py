"""
Profiles Router

Provides REST API endpoints for eLabFTW profile management:
- GET /api/profiles - List user's profiles
- POST /api/profiles - Create new profile
- DELETE /api/profiles/{id} - Delete profile
- PUT /api/profiles/{id}/order - Reorder profile
- POST /api/profiles/{id}/connect - Make a profile the session's active connection
- GET /api/profiles/active - Currently connected profile (no key)
- POST /api/profiles/disconnect - Clear the active connection

API keys are stored encrypted and are only ever decrypted on the server,
inside the proxy request path. No endpoint returns an API key.
"""

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from typing import List, Optional
import logging

from models import User, Profile, Session
from database import DatabaseManager, CryptoUtils
from logutil import log_safe
import proxy_policy
import request_limits

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/profiles", tags=["profiles"])

MAX_API_KEY_CHARS = 256
MAX_PROFILES_PER_USER = 20

# These will be set by main.py
db_manager: DatabaseManager = None
crypto_utils: CryptoUtils = None


def init_profiles(manager: DatabaseManager, crypto: CryptoUtils):
    """Initialize profiles router with database and crypto utilities."""
    global db_manager, crypto_utils
    db_manager = manager
    crypto_utils = crypto


# --- Request/Response Models ---

class CreateProfileRequest(BaseModel):
    """Profile creation request."""
    name: str = Field(..., min_length=1, max_length=100)
    server_url: str = Field(..., min_length=1, max_length=500)
    api_key: str = Field(..., min_length=1)


class ProfileResponse(BaseModel):
    """Profile information response (without API key)."""
    id: int
    name: str
    server_url: str
    display_order: int


class ReorderRequest(BaseModel):
    """Profile reorder request."""
    display_order: int


class MessageResponse(BaseModel):
    """Generic message response."""
    message: str


# --- Helper Functions ---

def _normalize_server_url(raw: str) -> str:
    """
    Trim, strip trailing slash and common page paths, default to https://
    when no scheme was given, and reject anything without a host.
    """
    from urllib.parse import urlparse
    import re

    u = (raw or "").strip()
    u = re.sub(r"/(register|login|experiments|index)\.php.*$", "", u)
    if re.match(r"^[a-z][a-z0-9+.-]*://", u, re.I) and not re.match(r"^https?://", u, re.I):
        raise HTTPException(status_code=422, detail="server_url must use http:// or https://")
    if u and not re.match(r"^https?://", u, re.I):
        u = "https://" + u
    u = u.rstrip("/")
    try:
        parsed = urlparse(u)
        host = parsed.hostname
        port = parsed.port  # raises ValueError for a non-numeric / out-of-range port
    except ValueError:
        raise HTTPException(status_code=422, detail="server_url has an invalid host or port")
    if parsed.scheme.lower() not in ("http", "https") or not host:
        raise HTTPException(status_code=422, detail="server_url must be an http(s) URL with a host, e.g. https://elab.example.org")
    # Rebuild as scheme://host[:port][/path] so odd spellings normalise (lower-case scheme/host).
    host_part = f"[{host.lower()}]" if ":" in host else host.lower()  # keep IPv6 brackets
    netloc = host_part + (f":{port}" if port else "")
    return f"{parsed.scheme.lower()}://{netloc}{parsed.path.rstrip('/')}"


async def get_current_user_from_session(request: Request) -> User:
    """Get current user from session, raise 401 if not authenticated."""
    from auth_router import require_auth
    return await require_auth(request)


# --- Endpoints ---

@router.get("", response_model=List[ProfileResponse])
async def list_profiles(request: Request):
    """
    List all profiles for the current user.
    
    Returns profiles ordered by display_order.
    """
    user = await get_current_user_from_session(request)
    
    async with db_manager.get_session() as db:
        result = await db.execute(
            select(Profile)
            .where(Profile.user_id == user.id)
            .order_by(Profile.display_order.asc(), Profile.id.asc())
        )
        profiles = result.scalars().all()
        
        return [
            ProfileResponse(
                id=p.id,
                name=p.name,
                server_url=p.server_url,
                display_order=p.display_order
            )
            for p in profiles
        ]


@router.post("", response_model=ProfileResponse)
async def create_profile(data: CreateProfileRequest, request: Request):
    """
    Create a new eLabFTW profile.
    
    The API key is encrypted before storage.
    """
    from auth_router import _authenticated_account, _session_account
    from main import validate_profile_server_url

    user = await get_current_user_from_session(request)
    request.state.limit_user = user.public_id
    proxy_policy.resolve_user.set(user.public_id)
    if len(data.api_key) > MAX_API_KEY_CHARS:
        raise request_limits.CodedHTTPError(
            400,
            "The API key is too long. Paste only the key created in eLabFTW.",
            "api_key_too_long",
            {},
            limit_name="api_key_too_long",
        )
    server_url = _normalize_server_url(data.server_url)
    await validate_profile_server_url(server_url)
    encrypted_key = crypto_utils.encrypt_api_key(data.api_key)

    async with db_manager.get_session(write=True) as db:
        # A reset can revoke the session while target validation is awaiting DNS.
        user = _authenticated_account(await _session_account(db, request))
        profile_count = await db.scalar(
            select(func.count()).select_from(Profile).where(Profile.user_id == user.id)
        )
        if profile_count >= MAX_PROFILES_PER_USER:
            raise request_limits.CodedHTTPError(
                409,
                "You can keep up to 20 connections. Delete one you do not use, then add this one.",
                "profile_limit",
                {},
                limit_name="profile_limit",
            )
        last_order = await db.scalar(select(Profile.display_order).where(
            Profile.user_id == user.id,
        ).order_by(Profile.display_order.desc()).limit(1))
        next_order = 0 if last_order is None else last_order + 1

        # Create profile
        profile = Profile(
            user_id=user.id,
            name=data.name,
            server_url=server_url,
            api_key_encrypted=encrypted_key,
            display_order=next_order
        )
        db.add(profile)
        await db.flush()
        
        logger.info(f"Profile created: {log_safe(data.name)} for user {log_safe(user.username)}")
        return ProfileResponse(
            id=profile.id,
            name=profile.name,
            server_url=profile.server_url,
            display_order=profile.display_order
        )


@router.delete("/{profile_id}", response_model=MessageResponse)
async def delete_profile(profile_id: int, request: Request):
    """
    Delete a profile.
    
    Users can only delete their own profiles.
    """
    user = await get_current_user_from_session(request)
    
    async with db_manager.get_session() as db:
        result = await db.execute(
            select(Profile)
            .where(Profile.id == profile_id, Profile.user_id == user.id)
        )
        profile = result.scalar_one_or_none()
        
        if not profile:
            raise HTTPException(status_code=404, detail="Profile not found")
        
        await db.delete(profile)
        await db.commit()
        
        logger.info(f"Profile deleted: {log_safe(profile.name)} for user {log_safe(user.username)}")
        return MessageResponse(message="Profile deleted")


@router.put("/{profile_id}/order", response_model=MessageResponse)
async def reorder_profile(profile_id: int, data: ReorderRequest, request: Request):
    """
    Change profile display order.
    """
    user = await get_current_user_from_session(request)
    
    async with db_manager.get_session() as db:
        result = await db.execute(
            select(Profile)
            .where(Profile.id == profile_id, Profile.user_id == user.id)
        )
        profile = result.scalar_one_or_none()
        
        if not profile:
            raise HTTPException(status_code=404, detail="Profile not found")
        
        profile.display_order = data.display_order
        await db.commit()
        
        return MessageResponse(message="Profile order updated")


# --- Active connection (session <-> profile) ---
#
# The browser never receives the eLabFTW API key. Connecting marks the
# profile as active on the server-side session; the proxy endpoints then
# resolve the key from the database for each request.

class ActiveProfileResponse(BaseModel):
    """Currently connected profile (no API key)."""
    id: int
    name: str
    server_url: str


@router.post("/{profile_id}/connect", response_model=ActiveProfileResponse)
async def connect_profile(profile_id: int, request: Request):
    """
    Mark a profile as the active connection for the current session.

    Users can only connect to their own profiles.
    """
    from auth_router import get_current_session

    user = await get_current_user_from_session(request)
    session = await get_current_session(request)

    async with db_manager.get_session() as db:
        result = await db.execute(
            select(Profile)
            .where(Profile.id == profile_id, Profile.user_id == user.id)
        )
        profile = result.scalar_one_or_none()
        if not profile:
            raise HTTPException(status_code=404, detail="Profile not found")

        result = await db.execute(select(Session).where(Session.id == session.id))
        db_session = result.scalar_one()
        db_session.active_profile_id = profile.id
        await db.commit()

        logger.info(f"Session connected to profile '{log_safe(profile.name)}' for user {log_safe(user.username)}")
        return ActiveProfileResponse(id=profile.id, name=profile.name, server_url=profile.server_url)


@router.get("/active", response_model=Optional[ActiveProfileResponse])
async def get_active_profile(request: Request):
    """
    Return the profile the current session is connected to, or null.

    Used by the frontend on startup to restore the connected state without
    keeping any credential in the browser.
    """
    user = await get_current_user_from_session(request)
    profile = await _resolve_active_profile(request, user.id)
    if profile is None:
        return None
    return ActiveProfileResponse(id=profile.id, name=profile.name, server_url=profile.server_url)


@router.post("/disconnect", response_model=MessageResponse)
async def disconnect_profile(request: Request):
    """Clear the active connection of the current session (keeps the login)."""
    from auth_router import get_current_session

    await get_current_user_from_session(request)
    session = await get_current_session(request)

    async with db_manager.get_session() as db:
        result = await db.execute(select(Session).where(Session.id == session.id))
        db_session = result.scalar_one()
        db_session.active_profile_id = None
        await db.commit()

    return MessageResponse(message="Disconnected")


async def _resolve_active_profile(request: Request, user_id: int) -> Optional[Profile]:
    """Load the session's active profile, verifying it belongs to the user."""
    from auth_router import get_current_session

    session = await get_current_session(request)
    if session is None or session.active_profile_id is None:
        return None

    async with db_manager.get_session() as db:
        result = await db.execute(
            select(Profile)
            .where(Profile.id == session.active_profile_id, Profile.user_id == user_id)
        )
        return result.scalar_one_or_none()


async def get_active_profile_and_key(request: Request):
    """
    Resolve the session's active profile and its decrypted API key.

    Returns:
        (profile, api_key) or (None, None) when the request has no valid
        session or no connected profile. Used by the proxy so that the key is
        only ever attached to requests for the profile's own server.
    """
    from auth_router import require_auth

    try:
        user = await require_auth(request)
    except HTTPException as exc:
        if exc.status_code in (401, 403):
            return None, None
        raise
    request.state.limit_user = user.public_id
    proxy_policy.resolve_user.set(user.public_id)
    profile = await _resolve_active_profile(request, user.id)
    if profile is None:
        return None, None
    return profile, crypto_utils.decrypt_api_key(profile.api_key_encrypted)
