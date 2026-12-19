"""
BenchLens - backend

FastAPI backend for the BenchLens web app (a mobile front end for eLabFTW): serves the built frontend,
proxies eLabFTW REST API (api/v2) calls with server-side credentials,
hosts the account/profile store, and (optionally) dispatches vision-LLM
requests through llm-mouths.
"""

from fastapi import APIRouter, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, Response, JSONResponse, PlainTextResponse
from starlette.requests import ClientDisconnect
from pydantic import BaseModel, ValidationError, ValidationInfo, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from typing import Optional, Dict, Any, List, Tuple
import logging
import httpx
import asyncio
import ipaddress
import re
from pathlib import Path
from functools import partial
from urllib.parse import urlsplit

import proxy_policy
import relay
import request_limits
_MOUTHS_REQUIRED_VERSION = "1.0.0.dev21"
_MOUTHS_INSTALL_HINT = (
    f"BenchLens requires its bundled llm_mouths/ folder (llm-mouths {_MOUTHS_REQUIRED_VERSION}). "
    "Get a fresh copy of BenchLens or rebuild with docker compose up -d --build.\n"
    f"BenchLens に同梱の llm_mouths/ フォルダ（llm-mouths {_MOUTHS_REQUIRED_VERSION}）が必要です。"
    "BenchLens を取り直すか、docker compose up -d --build で再ビルドしてください。"
)
try:
    import llm_mouths
except ImportError:
    raise SystemExit(_MOUTHS_INSTALL_HINT) from None
if getattr(llm_mouths, "__version__", None) != _MOUTHS_REQUIRED_VERSION:
    raise SystemExit(_MOUTHS_INSTALL_HINT)

import llm_registry
from llm_mouths import ConfigError, codes, login
from llm_mouths.config import KINDS, LEGACY_ENV, LEGACY_KINDS
from llm_mouths.messages import text as llm_message
from llm_registry import LLMError
from logutil import log_safe

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""
    
    # Application secret (name kept for compatibility with existing .env files):
    # used to derive the API-key encryption key. Not used for JWTs.
    jwt_secret: str

    # Optional fixed eLabFTW target for the /api/elabftw/* proxy. Users
    # normally connect to their own server through profiles (which go through
    # /api/proxy/*), so this is unset by default: no outbound request is made
    # to any third party unless you configure it.
    elabftw_url: Optional[str] = None


    # Preset eLabFTW servers offered as one-tap choices in the connect UI.
    # Format: "Display Name 1|https://url1,Display Name 2|https://url2".
    # Leave empty to show only the free-form URL input (no presets).
    preset_elabftw_urls: str = ""

    # TLS certificate verification for outbound HTTPS requests (fixed-URL
    # proxies and the connect-to-any-server proxy). Keep the default (True)
    # for production. Set TLS_VERIFY=false only when the target eLabFTW uses
    # a self-signed certificate on a trusted internal network.
    tls_verify: bool = True

    # Secure attribute of the session cookie. Keep the default (True) when the
    # app is served over HTTPS (production). Set SESSION_COOKIE_SECURE=false
    # only for plain-HTTP access such as local development or an SSH tunnel.
    session_cookie_secure: bool = True

    # Login session lifetime in hours. Sessions carry the active eLabFTW
    # profile, so this is also how long a connection survives without
    # re-login. Keep the default (24 h) unless the deployment context
    # justifies a longer lifetime.
    session_expiry_hours: int = 24

    # Names under which people open BenchLens, comma-separated, e.g.
    # "bench.example.org". IP addresses and localhost always work. See
    # _host_allowed().
    allowed_hosts: str = ""

    self_register: bool = True
    admin_validate: bool = True
    admins_create_users: bool = True
    max_pending_users: int = 100
    proxy_max_body_mib: int = 100

    @field_validator("max_pending_users", "proxy_max_body_mib", mode="before")
    @classmethod
    def _positive_integer_limit(cls, value, info: ValidationInfo):
        if isinstance(value, str) and re.fullmatch(r"[0-9]+", value):
            try:
                value = int(value)
            except ValueError:
                pass
        if type(value) is int and value >= 1:
            return value
        name = info.field_name.upper()
        raise SystemExit(
            f"Invalid setting {name}. Correction: Set {name} to an integer of at least 1.\n"
            f"設定 {name} の値が正しくありません。直し方: {name} を 1 以上の整数にしてください。"
        )

    @field_validator("self_register", "admin_validate", "admins_create_users", mode="before")
    @classmethod
    def _account_flag(cls, value, info: ValidationInfo):
        if isinstance(value, bool) or value in ("true", "false"):
            return value
        name = info.field_name.upper()
        raise SystemExit(
            f"Invalid setting {name}. Correction: Set {name} to true or false.\n"
            f"設定 {name} の値が正しくありません。直し方: {name} を true または false にしてください。"
        )

    # Which servers the connect-to-any-server proxy (/api/proxy/*) may reach
    # (see proxy_policy.py). Empty (default): any PUBLIC eLabFTW server; a
    # profile whose host resolves to a loopback, link-local or private address
    # is refused, so a user cannot turn the proxy on the app host's own network.
    # Set it to allow specific servers instead, including ones on a private
    # network: comma-separated "[scheme://]host[:port]" entries, each pinning
    # scheme, host and port (no scheme means https, no port means the default),
    # e.g. "elab.example.org,http://10.0.0.5:8080". The fixed ELABFTW_URL target
    # is always allowed.
    proxy_allowed_hosts: str = ""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore"
    )


# Initialize settings. A missing JWT_SECRET raises a pydantic ValidationError;
# turn it into the same actionable message as the placeholder check below.
try:
    settings = Settings()
except ValidationError as _e:  # pragma: no cover - exercised manually / by tests
    if any(error["loc"] == ("jwt_secret",) for error in _e.errors()):
        raise SystemExit(
            "JWT_SECRET is not set. Copy .env.example to .env and set JWT_SECRET to a "
            "long random string, e.g.\n"
            "  python3 -c \"import secrets; print(secrets.token_hex(32))\""
        )
    raise

# Values that ship in .env.example / compose defaults and must never be used
# for a real deployment. Refuse to start rather than run with a guessable
# secret (the session cookie and the API-key encryption both derive from it).
_PLACEHOLDER_SECRETS = {
    "",
    "your-secret-key",
    "changeme",
    "change-me",
    "secret",
    "default_insecure_secret_for_local_dev",
}


def _validate_secret(secret: Optional[str]) -> None:
    """Fail fast on a missing or placeholder JWT_SECRET; warn if short."""
    value = (secret or "").strip()
    if value.lower() in _PLACEHOLDER_SECRETS:
        raise SystemExit(
            "JWT_SECRET is not set or still has the placeholder value from "
            ".env.example. Set it to a long random string, e.g.\n"
            "  python3 -c \"import secrets; print(secrets.token_hex(32))\"\n"
            "and put the result in .env as JWT_SECRET=<value>."
        )
    if len(value) < 16:
        # Warn rather than refuse: existing deployments may have a short
        # secret, and changing it would make stored API keys undecryptable.
        logger.warning(
            "JWT_SECRET is shorter than 16 characters. For a new deployment "
            "use a long random string, e.g. python3 -c \"import secrets; "
            "print(secrets.token_hex(32))\". Do NOT change it on an existing "
            "deployment: stored API keys are encrypted with a key derived from it."
        )


_validate_secret(settings.jwt_secret)

_CONFIG_FIX_EN = {
    codes.CONFIG_INVALID: "Check the setting and use the documented type and value.",
    codes.CONFIG_UNKNOWN_KEY: "Remove the unknown setting or use a documented key.",
    codes.CONFIG_UNKNOWN_KIND: "Choose kind from " + ", ".join(sorted(KINDS)) + ".",
    codes.CONFIG_VERSION: "Set version to 1.",
    codes.CONFIG_REQUIRED: "Supply the required setting {field}.",
    codes.CONFIG_DUPLICATE_ID: "Use a unique id for each LLM.",
    codes.CONFIG_DEFAULT: "Set default to an id listed in mouths.",
    codes.CONFIG_READ_FAILED: "Point LLM_CONFIG to a readable JSON file.",
    codes.LOGIN_PATH_UNSAFE: "Set login_root to an absolute path.",
    codes.LOGIN_ROOT_MISSING: "Set login_root at the top level of the configuration.",
    codes.RETIRED_KIND: "Remove the retired LLM or executable. Use gemini-api for Gemini.",
    codes.KIND_UNIMPLEMENTED: "Choose an implemented LLM kind.",
    codes.STRUCTURED_UNSUPPORTED: "Set structured to false or omit it for anthropic-api.",
}
_CONFIG_FIELD_FIX_EN = {
    codes.CONFIG_INVALID: {
        "config": "Use a JSON object for the top-level configuration.",
        "mouths": "Use a JSON array of LLM objects for mouths.",
        "login_root": "Set login_root to a non-empty path string.",
        "max_commands_per_login": "Set max_commands_per_login to an integer of at least 1.",
        "max_commands_total": "Set max_commands_total to an integer of at least 1.",
        "label": "Set label to a non-empty string.",
        "model": "Set model to a non-empty string.",
        "executable": "Set executable to a non-empty string.",
        "base_url": "Set base_url to a non-empty string.",
        "api_key_env": "Set api_key_env to a non-empty environment variable name.",
        "enabled": "enabled must be true or false.",
        "images": "images must be true or false.",
        "confirmed": "confirmed must be true or false.",
        "structured": "structured must be true or false.",
        "external": "external must be true or false.",
        "timeout": "Set timeout to a positive, finite number of seconds.",
        "models": "Set models to an object mapping task names to model strings.",
        "search_paths": "Set search_paths to a list of path strings.",
        "image_limits": "Use an object for image_limits.",
        "num_ctx": "Set num_ctx to a positive integer.",
        "think": "Set think to true, false or null.",
    },
    codes.CONFIG_REQUIRED: {
        "id": "Set id to a non-empty string.",
        "api_key_env": "Set api_key_env to the name of the environment variable holding the key.",
        "base_url": "Set base_url to the URL of the OpenAI-compatible service.",
        "LLM_KIND": "Set LLM_KIND to the LLM kind.",
    },
    codes.CONFIG_LEGACY_KEY: {
        "defaults": "Set the LLM and model in the configuration.",
        "task_fallback": "Set the task name in the request and list its model in models.",
        "backends": "Set version to 1 and list the LLMs in mouths.",
        "type": "Use kind.",
        "json_schema": "Use structured.",
        "config_dir": "Use login_root at the top level.",
        "codex_home": "Use login_root at the top level.",
        "image_free_tasks": "Use images on the LLM. Omit images from requests for tasks that do not need them.",
        "attachment_char_budget": "Limit attachments when building the request.",
        "input_token_factor": "Use the LLM's built-in input size check.",
        "input_token_slack": "Use the LLM's built-in input size check.",
        "disable_features": "Use the LLM's built-in settings for disabling tools.",
        "extra_args": "Use the LLM's default command arguments.",
    },
    codes.RETIRED_KIND: {"executable": "Specify the claude or codex executable."},
}
_LEGACY_ENV_FIX_EN = {
    "LLM_PROVIDER": "Use LLM_KIND.",
    "LLM_CLI_HOME": "Use LLM_LOGIN_ROOT.",
    "LLM_CLI_MODEL": "Use LLM_MODEL.",
    "LLM_ENABLED": "Omit the LLM from the configuration or set enabled to false.",
    "LLM_API_KEY": "Set LLM_API_KEY_ENV to the name of the variable that holds the key.",
}


def _config_fix_en(exc):
    field = exc.args_.get("field")
    replacement = exc.args_.get("replacement", "")
    if exc.code == codes.CONFIG_LEGACY_KIND:
        legacy_kind = exc.args_.get("legacy_env_kind")
        if legacy_kind in LEGACY_KINDS:
            return f"LLM_KIND={legacy_kind} is retired. Use LLM_KIND={LEGACY_KINDS[legacy_kind]}."
        kind = replacement.removesuffix(" に直す")
        if kind in LEGACY_KINDS.values():
            return f"Use kind={kind}."
    if exc.code == codes.CONFIG_INVALID:
        if field == "images" and "LLM_IMAGES" in replacement:
            return "LLM_IMAGES must be true or false."
        if field == "timeout" and "LLM_TIMEOUT" in replacement:
            return "Set LLM_TIMEOUT to a positive, finite number of seconds."
        if field == "LLM_CONFIG":
            return _CONFIG_FIX_EN[codes.CONFIG_READ_FAILED]
        if field == "external" and "openai-api" in replacement:
            return "Use external only for ollama or openai-api."
        if field == "image_limits":
            if "mime_types" in replacement:
                return "Set mime_types to a list of non-empty strings."
            if "整数" in replacement:
                return "Use non-negative integers for the image limits."
        if field is None and "1〜64" in exc.fix:
            return "Use 1 to 64 lowercase letters, digits, hyphens or underscores for id."
    if exc.code == codes.CONFIG_UNKNOWN_KEY and field:
        if "画像上限" in replacement:
            return f"Remove {field} or use max_count, max_image_bytes, max_total_bytes or mime_types."
        return f"Remove {field} or use a documented key."
    fixes = _CONFIG_FIELD_FIX_EN.get(exc.code, {})
    return fixes.get(field) or _CONFIG_FIX_EN.get(
        exc.code, "Check the LLM configuration in README.md."
    ).format(field=field)


def _llm_config_error(exc):
    if exc.code == codes.CONFIG_LEGACY_ENV:
        names = exc.args_["names"]
        en = "\n".join(llm_message(exc.code, {
            "field": name, "replacement": _LEGACY_ENV_FIX_EN[name].rstrip("."),
        }, lang="en") for name in names)
        ja = "\n".join(llm_message(exc.code, {
            "field": name, "replacement": LEGACY_ENV[name],
        }, lang="ja") for name in names)
        return f"LLM configuration error ({exc.code}): {en}\nLLM 設定エラー: {ja}"
    fix = _config_fix_en(exc)
    en = llm_message(exc.code, {**exc.args_, "replacement": fix.rstrip(".")}, lang="en")
    ja = llm_message(exc.code, exc.args_, lang="ja")
    if "Correction:" not in en:
        en += f" Correction: {fix}"
    if "直し方:" not in ja:
        ja += f" 直し方: {exc.fix}"
    return f"LLM configuration error ({exc.code}): {en}\nLLM 設定エラー: {ja}"


try:
    llm_registry.configure(env_file=Settings.model_config["env_file"])
except ConfigError as exc:
    raise SystemExit(_llm_config_error(exc)) from None

# Refuse to start on a malformed allowlist: a typo must not silently open the
# proxy (or silently close it) once the app is running.
try:
    proxy_policy.parse_allowlist(settings.proxy_allowed_hosts)
except ValueError as _e:
    raise SystemExit(f"{_e}. Expected comma-separated [scheme://]host[:port] entries.")


class ServiceClient:
    """
    Base HTTP client with retry logic and error handling for service communication.
    
    Implements exponential backoff retry strategy for handling transient failures
    when communicating with dependent services.
    """
    
    def __init__(self, service_name: str, base_url: str, max_retries: int = 3, initial_delay: float = 1.0):
        """
        Initialize service client.
        
        Args:
            service_name: Name of the service for logging
            base_url: Base URL of the service
            max_retries: Maximum number of retry attempts
            initial_delay: Initial delay in seconds for exponential backoff
        """
        self.service_name = service_name
        self.base_url = base_url.rstrip('/')
        self.max_retries = max_retries
        self.initial_delay = initial_delay
        self._client: Optional[httpx.AsyncClient] = None
        logger.info(f"Initialized {service_name} client with base URL: {base_url}")
    
    async def _get_client(self) -> httpx.AsyncClient:
        """Get or create HTTP client instance."""
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=30.0, verify=settings.tls_verify,
                limits=httpx.Limits(max_connections=None, max_keepalive_connections=20),
            )
        return self._client
    
    async def close(self):
        """Close the HTTP client."""
        if self._client is not None:
            await self._client.aclose()
            self._client = None
            logger.info(f"Closed {self.service_name} client")
    
    async def open_stream(
        self, client: httpx.AsyncClient, method: str, url: str, **kwargs,
    ) -> httpx.Response:
        """Retry the fixed GET until response headers arrive."""
        for attempt in range(self.max_retries):
            try:
                logger.info(f"[{self.service_name}] {method} {log_safe(url)} (attempt {attempt + 1}/{self.max_retries})")
                
                request = client.build_request(method, url, **kwargs)
                response = await client.send(request, stream=True)
                
                # Log successful response
                logger.info(f"[{self.service_name}] Response: {response.status_code}")
                
                # Return response for any status code (let caller handle errors)
                return response
                
            except httpx.ConnectError as e:
                logger.warning(f"[{self.service_name}] Connection error on attempt {attempt + 1}/{self.max_retries}: {str(e)}")
                if attempt < self.max_retries - 1:
                    delay = self.initial_delay * (2 ** attempt)
                    logger.info(f"[{self.service_name}] Retrying in {delay:.1f} seconds...")
                    await asyncio.sleep(delay)
                else:
                    logger.error(f"[{self.service_name}] All retry attempts exhausted")
                    raise HTTPException(
                        status_code=503,
                        detail=f"{self.service_name} is unavailable: Connection failed after {self.max_retries} attempts"
                    )
            
            except httpx.TimeoutException as e:
                logger.warning(f"[{self.service_name}] Timeout on attempt {attempt + 1}/{self.max_retries}: {str(e)}")
                if attempt < self.max_retries - 1:
                    delay = self.initial_delay * (2 ** attempt)
                    logger.info(f"[{self.service_name}] Retrying in {delay:.1f} seconds...")
                    await asyncio.sleep(delay)
                else:
                    logger.error(f"[{self.service_name}] All retry attempts exhausted")
                    raise HTTPException(
                        status_code=504,
                        detail=f"{self.service_name} timeout: Request timed out after {self.max_retries} attempts"
                    )
            
            except Exception as e:
                logger.error(f"[{self.service_name}] Unexpected error on attempt {attempt + 1}/{self.max_retries}: {str(e)}")
                if attempt < self.max_retries - 1:
                    delay = self.initial_delay * (2 ** attempt)
                    logger.info(f"[{self.service_name}] Retrying in {delay:.1f} seconds...")
                    await asyncio.sleep(delay)
                else:
                    logger.error(f"[{self.service_name}] All retry attempts exhausted")
                    raise HTTPException(
                        status_code=500,
                        detail=f"{self.service_name} error"  # the cause is in the server log above
                    )
        
        # Should never reach here, but just in case
        raise HTTPException(
            status_code=500,
            detail=f"{self.service_name}: Unexpected error in retry logic"
        )
    
    async def check_health(self, health_path: str = "/health") -> bool:
        """
        Check if the service is healthy.
        
        Args:
            health_path: Path to health check endpoint
        
        Returns:
            True if service is healthy, False otherwise
        """
        try:
            client = await self._get_client()
            response = await client.get(f"{self.base_url}{health_path}", timeout=5.0)
            is_healthy = response.status_code < 500
            
            if is_healthy:
                logger.info(f"[{self.service_name}] Health check passed")
            else:
                logger.warning(f"[{self.service_name}] Health check failed with status {response.status_code}")
            
            return is_healthy
        except Exception as e:
            logger.warning(f"[{self.service_name}] Health check failed: {str(e)}")
            return False


# Initialize service clients
elabftw_client = (
    ServiceClient("eLabFTW", settings.elabftw_url, max_retries=3, initial_delay=1.0)
    if settings.elabftw_url
    else None
)

# Create FastAPI application
app = FastAPI(
    title="BenchLens",
    description="Backend for BenchLens, a mobile image-capture front end for eLabFTW",
    version="1.0.0",
    # No interactive API docs: they would be reachable anonymously and pull
    # Swagger UI assets from a third-party CDN. The route list is in README.
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)


# Security headers on every response. The proxies set their own, stricter
# Content-Security-Policy ("sandbox"), which setdefault() leaves in place. The
# HTML policy here carries only the directives a <meta> tag cannot express;
# the page's own script/style/image rules travel in index.html (built in by
# frontend/vite.config.js, where the hashes of Vite's inline scripts are known).
_HTML_SECURITY_HEADERS = {
    "Content-Security-Policy": "frame-ancestors 'self'; base-uri 'self'; object-src 'none'",
    "Referrer-Policy": "no-referrer",
}


def _parse_allowed_hosts(value):
    """Names from ALLOWED_HOSTS as browsers send them; schemes and ports are ignored."""
    names = set()
    for entry in filter(None, re.split(r"[,\s]+", value)):
        try:
            name = urlsplit(entry if "//" in entry else f"//{entry}").hostname or ""
            name = name.rstrip(".").encode("idna").decode()
        except ValueError:
            name = ""
        if not re.fullmatch(r"[a-z0-9_.:-]+", name):
            raise SystemExit(
                f"Invalid setting ALLOWED_HOSTS: {entry!r}. Correction: List full host names separated by "
                "commas, e.g. bench.example.org (no wildcards).\n"
                f"設定 ALLOWED_HOSTS の値が正しくありません: {entry!r}。直し方: ホスト名をそのままコンマで区切って"
                "書いてください。例: bench.example.org（* は使えません）。"
            )
        names.add(name)
    return frozenset(names)


_ALLOWED_HOSTS = _parse_allowed_hosts(settings.allowed_hosts)


def _host_allowed(request):
    """Refuse names the operator did not list.

    Another page can point its own name at this server (DNS rebinding, or mDNS
    for *.local on the same network) and then use the visitor's browser to reach
    it. It cannot do that with an IP address or localhost.
    """
    try:
        name = (urlsplit("//" + request.headers.get("host", "")).hostname or "").rstrip(".")
    except ValueError:
        return False
    if name in {"", "localhost"} or name.endswith(".localhost") or name in _ALLOWED_HOSTS:
        return True
    try:
        return bool(ipaddress.ip_address(name))
    except ValueError:
        return False


@app.middleware("http")
async def _security_headers(request: Request, call_next):
    origins = request.headers.getlist("origin")
    if not _host_allowed(request):
        response = PlainTextResponse(
            "BenchLens does not answer under this host name. If you run this server, "
            "add the name to ALLOWED_HOSTS and restart.\n"
            "この名前では BenchLens を開けません。サーバーを動かしている人は、"
            "ALLOWED_HOSTS にこの名前を足して起動し直してください。\n",
            status_code=421,
        )
    elif request.method not in {"GET", "HEAD", "OPTIONS"} and origins and not _same_site(request, origins):
        error = auth.account_error(403, "cross_site")
        response = JSONResponse(status_code=error.status_code, content={"detail": error.detail})
    else:
        response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    if response.headers.get("content-type", "").startswith("text/html"):
        for name, value in _HTML_SECURITY_HEADERS.items():
            response.headers.setdefault(name, value)
    return response


app.add_middleware(
    request_limits.BodyLimitMiddleware,
    relay_limit=settings.proxy_max_body_mib * request_limits.MIB,
)


@app.exception_handler(request_limits.CodedHTTPError)
async def coded_error_response(request: Request, exc: request_limits.CodedHTTPError):
    if exc.limit_name:
        request_limits.note_limit(exc.limit_name, getattr(request.state, "limit_user", None))
    headers = exc.headers
    if isinstance(exc, request_limits.BodyStalled):
        headers = {**(headers or {}), "Connection": "close"}
    return JSONResponse(
        status_code=exc.status_code, content=request_limits.error_body(exc), headers=headers,
    )


@app.exception_handler(RequestValidationError)
async def request_validation_error_response(request: Request, exc: RequestValidationError):
    detail = [{key: error[key] for key in ("loc", "msg", "type")} for error in exc.errors()[:20]]
    return JSONResponse(status_code=422, content={"detail": detail})


def _loopback_host(name):
    if name == "localhost":
        return True
    try:
        address = ipaddress.ip_address(name)
    except ValueError:
        return False
    return address.is_loopback if address.version == 4 else address == ipaddress.IPv6Address("::1")


def _same_site(request, origins):
    hosts = request.headers.getlist("host")
    if len(origins) != 1 or len(hosts) != 1:
        return False
    if any(char.isspace() or char in "\\,?#" for char in origins[0] + hosts[0]):
        return False
    try:
        origin = urlsplit(origins[0])
        host = urlsplit("//" + hosts[0])
        scheme = origin.scheme.lower()
        if auth.cookie_secure and scheme != "https" and not _loopback_host(host.hostname):
            return False
        default_port = {"http": 80, "https": 443}.get(scheme)
        if (default_port is None or not origin.hostname or origin.path or host.path
                or origin.username is not None or host.username is not None):
            return False
        return (
            origin.hostname == host.hostname
            and (origin.port if origin.port is not None else default_port)
            == (host.port if host.port is not None else default_port)
        )
    except ValueError:
        return False


# Initialize database and crypto utilities
from database import (
    DatabaseManager,
    DATABASE_PATH,
    CryptoUtils,
    get_encryption_key,
    get_legacy_encryption_key,
    load_or_create_salt,
)
import auth_router as auth
from auth_router import admin_router, router as auth_router, init_auth
from models import User
from manage_users import RecoveryListener
from sqlalchemy import select, update
from sqlalchemy.exc import SQLAlchemyError
from profiles_router import router as profiles_router, init_profiles, get_active_profile_and_key

db_manager = DatabaseManager()
crypto_utils = CryptoUtils(
    get_encryption_key(settings.jwt_secret, load_or_create_salt()),
    legacy_key=get_legacy_encryption_key(settings.jwt_secret),
)

# Initialize routers with dependencies
init_auth(
    db_manager,
    crypto_utils,
    secure_cookie=settings.session_cookie_secure,
    session_expiry_hours=settings.session_expiry_hours,
    registration=auth.RegistrationSettings(
        settings.self_register, settings.admin_validate, settings.admins_create_users,
        settings.max_pending_users,
    ),
)
init_profiles(db_manager, crypto_utils)

# Include routers
app.include_router(auth_router)
app.include_router(admin_router)
app.include_router(profiles_router)


@app.on_event("startup")
async def init_database_on_startup():
    """Initialize database on application startup."""
    logger.info("Initializing database...")
    await db_manager.init_db()
    if await _no_users(db_manager):
        logger.warning("no_administrator_yet | No administrator yet. | 管理する人がまだいません。")
    logger.info("Database initialized successfully")


async def _no_users(manager):
    async with manager.get_session() as db:
        return await db.scalar(select(User.id).limit(1)) is None


@app.on_event("shutdown")
async def close_database_on_shutdown():
    """Close database connections on shutdown."""
    await db_manager.close()


# Setup static files serving for React frontend
FRONTEND_DIST = Path(__file__).parent / "frontend" / "dist"
if FRONTEND_DIST.exists():
    logger.info(f"Mounting static files from: {FRONTEND_DIST}")
    app.mount("/assets", StaticFiles(directory=str(FRONTEND_DIST / "assets")), name="assets")
else:
    logger.warning(f"Frontend dist directory not found: {FRONTEND_DIST}")


class HealthResponse(BaseModel):
    """Health check response model."""
    status: str
    service: str
    version: str
    dependencies: Dict[str, str]


@app.get("/health", response_model=HealthResponse)
async def health_check():
    """
    Health check endpoint.
    
    Returns the health status of the BenchLens backend
    and its dependencies.
    """
    logger.info("Performing health check...")
    
    dependencies = {
        "elabftw": "unknown"
    }
    
    # Check eLabFTW connectivity
    logger.info("Checking eLabFTW connectivity...")
    if elabftw_client is None:
        dependencies["elabftw"] = "not_configured"
    elif await elabftw_client.check_health(health_path="/"):
        dependencies["elabftw"] = "healthy"
    else:
        dependencies["elabftw"] = "unreachable"
        
    logger.info(f"Health check complete: {dependencies}")
    
    return HealthResponse(
        status="healthy",
        service="BenchLens",
        version="1.0.0",
        dependencies=dependencies
    )


@app.get("/api")
async def api_root():
    """API root endpoint providing basic service information."""
    return {
        "service": "BenchLens",
        "description": "Backend service for mobile application",
        "version": "1.0.0",
        "endpoints": {
            "health": "/health",
            "config": "/api/config",
            "elabftw": "/api/elabftw",
            "proxy": "/api/proxy/{encoded_url}/{path}"
        }
    }


def _parse_preset_servers(raw: str) -> List[Dict[str, str]]:
    """
    Parse the PRESET_ELABFTW_URLS setting into a list of {name, url} entries.

    Format: "Display Name 1|https://url1,Display Name 2|https://url2".
    An entry without a '|' uses its URL as the display name. Blank/whitespace
    entries and entries without a URL are skipped. Returns [] when unset.
    """
    servers: List[Dict[str, str]] = []
    for entry in (raw or "").split(","):
        entry = entry.strip()
        if not entry:
            continue
        if "|" in entry:
            name, url = entry.split("|", 1)
            name, url = name.strip(), url.strip()
        else:
            name = url = entry
        if url:
            servers.append({"name": name or url, "url": url})
    return servers


@app.get("/api/config")
async def get_config(response: Response):
    """
    Return client-facing configuration.

    `preset_servers` is the list of one-tap eLabFTW server choices configured
    via PRESET_ELABFTW_URLS. It is an empty list when none are configured, in
    which case the frontend shows only the free-form URL input.
    """
    registration = auth.registration_settings
    response.headers["Cache-Control"] = "no-store"
    first_registration = await _no_users(auth.db_manager)
    return {
        "preset_servers": _parse_preset_servers(settings.preset_elabftw_urls),
        "self_register": registration.self_register,
        "registration_pending": registration.self_register and registration.admin_validate and not first_registration,
        "first_registration": first_registration,
    }


async def _require_login(request: Request) -> None:
    """Raise 401 unless the request carries a valid login session."""
    await auth.require_auth(request)


def _origin_of(url: str) -> str:
    """Normalise a URL to scheme://host[:port] (lower-case) for origin comparison."""
    return proxy_policy.origin_of(url)


async def _elabftw_auth_headers(request: Request, target_url: str) -> Dict[str, str]:
    """
    Build the Authorization header for an outbound eLabFTW request.

    The API key is resolved on the server from the session's active profile
    (see profiles_router) and is attached ONLY when the request target has
    the same origin (scheme, host, port) as that profile's server_url. This
    guarantees a stored key is never sent to any host other than the server
    it was registered for, regardless of what URL the client asks the proxy
    to reach. The browser never sends or receives the key, and any
    client-supplied Authorization header is ignored.

    Raises:
        HTTPException 401 when the request has no valid session or no
        connected profile; 403 when the target is not the profile's server.
    """
    profile, api_key = await get_active_profile_and_key(request)
    if profile is None or not api_key:
        raise HTTPException(status_code=401, detail="Not connected to an eLabFTW profile")
    if _origin_of(target_url) != _origin_of(profile.server_url):
        logger.warning(
            f"Refused to forward profile credentials: target {_log_safe(_origin_of(target_url))} "
            f"is not the connected profile's server {_log_safe(_origin_of(profile.server_url))}"
        )
        raise HTTPException(status_code=403, detail="Proxy target does not match the connected profile's server")
    return {"Authorization": api_key}


def _log_safe(text: str) -> str:
    """Render a request-derived value for a log line (see logutil.log_safe)."""
    return log_safe(text)


# Only the eLabFTW REST API may be reached through the proxies: the frontend
# never asks for anything else, and this keeps a user (or a note body that
# links into the proxy) from fetching arbitrary pages of the target server.
_API_PATH_RE = re.compile(r"^api/v2(?:/|$)")


def _split_proxy_target(encoded_url: str) -> Tuple[str, str]:
    """
    Split the /api/proxy/{encoded_url} route parameter into (origin, api_path).

    The frontend sends encodeURIComponent(origin) + "/api/v2/...". The ASGI
    server normally decodes the percent-encoding once before routing, so the
    parameter arrives as "https://host[:port]/api/v2/..."; a server that keeps
    it encoded hands over "https%3A%2F%2Fhost/api/v2/...". Both are accepted.
    """
    from urllib.parse import unquote

    head, _, rest = encoded_url.partition("/")
    if "%" in head:
        candidate = unquote(head) + ("/" + rest if rest else "")
    else:
        candidate = encoded_url
    m = re.match(r"^(https?):/+([^/?#]+)(?:/(.*))?$", candidate, re.I)
    if not m:
        raise HTTPException(status_code=403, detail="Malformed proxy target")
    origin = f"{m.group(1).lower()}://{m.group(2)}"
    try:
        from urllib.parse import urlsplit
        urlsplit(origin).port  # a netloc the URL parser rejects (stray bracket, bad port) is refused here
    except ValueError:
        raise HTTPException(status_code=403, detail="Malformed proxy target")
    return origin, m.group(3) or ""


def _check_api_path(api_path: str) -> None:
    """Validate the once-decoded path, before URL parsing or adding a query."""
    if not _API_PATH_RE.match(api_path):
        raise HTTPException(status_code=403, detail="Only eLabFTW API paths (api/v2/...) can be proxied")
    for segment in api_path.split("/"):
        if not re.fullmatch(r"[A-Za-z0-9._~-]*", segment) or (segment and not segment.strip(".")):
            raise HTTPException(status_code=403, detail="Invalid proxy path")


async def _forward_api(request, method, url, headers, **options):
    # httpx includes the query in raw_path. Only inspect the outgoing path.
    path = httpx.URL(url).raw_path.partition(b"?")[0]
    if (not path.startswith(b"/api/v2/")
            or any(part in (b".", b"..") for part in path.split(b"/"))
            or re.search(rb"%(?:2e|2f|5c)", path, re.I)):
        raise HTTPException(status_code=403, detail="Invalid proxy path")
    return await relay.forward(request, method, url, headers, **options)


async def _resolve_proxy_target(url: str) -> proxy_policy.ResolvedTarget:
    """
    Apply the outbound target policy (proxy_policy) to a full proxy URL.

    Returns the request to make (pinned to the checked address in the default
    mode) or raises 403. Must be called with the full reconstructed URL, not
    the raw path segment, whose percent-encoding the ASGI server may already
    have decoded.
    """
    try:
        return await proxy_policy.resolve_target(
            url, allowlist=settings.proxy_allowed_hosts, implicit=(settings.elabftw_url,)
        )
    except proxy_policy.TargetRefused as e:
        logger.warning(f"Rejected proxy target {_log_safe(url)}: {e}")
        raise HTTPException(status_code=403, detail=f"Proxy target not allowed: {e}")


async def validate_profile_server_url(server_url: str) -> None:
    """
    Refuse a profile server_url the proxy could never reach under the current
    policy (called from profiles_router on profile creation), so the user
    learns at setup time rather than at the first proxied request.
    """
    try:
        await proxy_policy.resolve_target(
            server_url, allowlist=settings.proxy_allowed_hosts, implicit=(settings.elabftw_url,)
        )
    except proxy_policy.TargetRefused as e:
        raise HTTPException(status_code=422, detail=f"server_url is not allowed: {e}")


def _new_relay_client():
    return httpx.AsyncClient(
        timeout=30.0, verify=settings.tls_verify, limits=httpx.Limits(max_connections=None),
    )


def _external_proxy_error(exc, method):
    prefix = "Error proxying" if method == "GET" else f"Error proxying {method}"
    logger.error(f"{prefix} to external server: {str(exc)}")
    return HTTPException(status_code=502, detail="Proxy error while contacting the eLabFTW server")


def _fixed_proxy_error(exc, method):
    prefix = "Unexpected error proxying" if method == "GET" else f"Unexpected error proxying {method}"
    logger.error(f"{prefix} to eLabFTW: {str(exc)}")
    return HTTPException(status_code=500, detail="Unexpected error communicating with the eLabFTW server")


# Dynamic proxy for external eLabFTW servers
@app.get("/api/proxy/{encoded_url:path}")
async def proxy_external_get(encoded_url: str, request: Request):
    """
    Proxy requests to external eLabFTW servers.
    The URL is encoded in the path to avoid CORS issues.
    Format: /api/proxy/{encoded_base_url}/{api_path}
    """
    # Split the target origin and the API path
    base_url, api_path = _split_proxy_target(encoded_url)

    # Include query parameters
    query_string = str(request.query_params)
    full_path = api_path
    if query_string:
        full_path = f"{api_path}?{query_string}"

    full_url = f"{base_url}/{full_path}"
    logger.info(f"Proxying to external eLabFTW: {_log_safe(full_url)}")

    try:
        headers = await _elabftw_auth_headers(request, full_url)
        _check_api_path(api_path)
        target = await _resolve_proxy_target(full_url)
    except HTTPException:
        raise
    except Exception as exc:
        raise _external_proxy_error(exc, "GET") from exc

    return await _forward_api(
        request, "GET", target.url, {**headers, **target.headers},
        extensions=target.extensions, create_client=_new_relay_client,
        limit_mib=settings.proxy_max_body_mib,
        map_error=lambda exc: _external_proxy_error(exc, "GET"),
    )


@app.post("/api/proxy/{encoded_url:path}")
async def proxy_external_post(encoded_url: str, request: Request):
    """Proxy POST requests to external eLabFTW servers."""
    return await _proxy_external_write(encoded_url, request, "POST")


@app.patch("/api/proxy/{encoded_url:path}")
async def proxy_external_patch(encoded_url: str, request: Request):
    """Proxy PATCH requests to external eLabFTW servers."""
    return await _proxy_external_write(encoded_url, request, "PATCH")


async def _proxy_external_write(encoded_url: str, request: Request, method: str):
    """Shared body of the dynamic POST/PATCH proxies (JSON and multipart bodies)."""
    base_url, api_path = _split_proxy_target(encoded_url)

    full_url = f"{base_url}/{api_path}"
    logger.info(f"Proxying {method} to external eLabFTW: {_log_safe(full_url)}")

    try:
        headers = await _elabftw_auth_headers(request, full_url)
        _check_api_path(api_path)
        target = await _resolve_proxy_target(full_url)

        content_type = request.headers.get("content-type", "")
        if content_type:
            headers["Content-Type"] = content_type
        headers.update(target.headers)
    except HTTPException:
        raise
    except Exception as exc:
        raise _external_proxy_error(exc, method) from exc

    return await _forward_api(
        request, method, target.url, headers,
        extensions=target.extensions, create_client=_new_relay_client,
        limit_mib=settings.proxy_max_body_mib,
        map_error=lambda exc: _external_proxy_error(exc, method),
    )


# API proxy routes - MUST be defined before catch-all routes
@app.get("/api/elabftw/{path:path}")
async def proxy_elabftw(path: str, request: Request):
    """
    Proxy requests to eLabFTW service.

    This endpoint forwards requests to the eLabFTW service using
    the configured internal URL. Includes automatic retry logic with
    exponential backoff for handling transient failures.
    """
    # Include query parameters in the path
    query_string = str(request.query_params)
    full_path = path
    if query_string:
        full_path = f"{path}?{query_string}"

    await _require_login(request)
    if elabftw_client is None:
        raise HTTPException(status_code=503, detail="ELABFTW_URL is not configured; connect through a profile instead")
    _check_api_path(path)

    logger.info(f"Received request to proxy to eLabFTW: /{_log_safe(full_path)}")

    try:
        # Authorization is resolved on the server from the session's profile and
        # only attached if the fixed target is that profile's server
        headers = await _elabftw_auth_headers(request, settings.elabftw_url)

        client = await elabftw_client._get_client()
        url = f"{elabftw_client.base_url}/{full_path.lstrip('/')}"
    except HTTPException:
        raise
    except Exception as exc:
        raise _fixed_proxy_error(exc, "GET") from exc

    return await _forward_api(
        request, "GET", url, headers, client=client, open_stream=elabftw_client.open_stream,
        limit_mib=settings.proxy_max_body_mib, map_error=lambda exc: _fixed_proxy_error(exc, "GET"),
    )


@app.post("/api/elabftw/{path:path}")
async def proxy_elabftw_post(path: str, request: Request):
    """
    Proxy POST requests to eLabFTW service.

    This endpoint forwards POST requests to the eLabFTW service using
    the configured internal URL.
    Supports both JSON and multipart/form-data (file uploads).
    """
    return await _proxy_elabftw_write(path, request, "POST")


@app.patch("/api/elabftw/{path:path}")
async def proxy_elabftw_patch(path: str, request: Request):
    """
    Proxy PATCH requests to eLabFTW service.

    This endpoint forwards PATCH requests to the eLabFTW service using
    the configured internal URL. Used for updating experiments.
    """
    return await _proxy_elabftw_write(path, request, "PATCH")


async def _proxy_elabftw_write(path: str, request: Request, method: str):
    """
    Internal helper to proxy POST/PATCH requests to eLabFTW service.
    """
    await _require_login(request)
    if elabftw_client is None:
        raise HTTPException(status_code=503, detail="ELABFTW_URL is not configured; connect through a profile instead")
    _check_api_path(path)
    logger.info(f"Received {method} request to proxy to eLabFTW: /{_log_safe(path)}")

    try:
        # Authorization is resolved on the server from the session's profile and
        # only attached if the fixed target is that profile's server
        headers = await _elabftw_auth_headers(request, settings.elabftw_url)

        content_type = request.headers.get("content-type", "")
        if content_type:
            headers["Content-Type"] = content_type
            logger.info(f"Content-Type: {_log_safe(content_type)}")

        client = await elabftw_client._get_client()
        url = f"{elabftw_client.base_url}/{path.lstrip('/')}"
        logger.info(f"[eLabFTW] {method} {_log_safe(url)}")
    except HTTPException:
        raise
    except Exception as exc:
        raise _fixed_proxy_error(exc, method) from exc

    return await _forward_api(
        request, method, url, headers, client=client, log_upload=True,
        limit_mib=settings.proxy_max_body_mib, map_error=lambda exc: _fixed_proxy_error(exc, method),
    )


# ---------------------------------------------------------------------------
# LLM routes
# ---------------------------------------------------------------------------

_LLM_HTTP_STATUS = {
    codes.AI_OFF: 503,
    codes.RULES_NOT_DELIVERED: 500,
    codes.MOUTH_NOT_FOUND: 400,
    codes.MODEL_NOT_ALLOWED: 400,
    codes.IMAGE_TYPE_UNSUPPORTED: 400,
    llm_registry.IMAGES_REQUIRED: 400,
    llm_registry.ACCOUNT_DELETING: 409,
    codes.IMAGES_TOO_MANY: 400,
    codes.IMAGE_TOO_LARGE: 400,
    codes.INPUT_TOO_LARGE: 413,
    codes.CONTEXT_TOO_LARGE: 413,
    codes.COMMANDS_BUSY: 429,
    llm_registry.LOGIN_BUSY: 429,
    codes.LOGIN_TIMEOUT: 408,
    codes.LOGIN_CODE_INVALID: 400,
    codes.LOGIN_HANDLE_CLOSED: 404,
    codes.INVALID_USER_ID: 409,
    codes.NO_LOGIN_FOR_USER: 409,
    codes.LOGIN_EXPIRED: 409,
    codes.LOGIN_STATE_UNKNOWN: 409,
    codes.NOT_CONFIRMED: 409,
    codes.BACKEND_UNAVAILABLE: 409,
    codes.NO_KEY: 409,
    codes.KEY_ENV_MISSING: 409,
    codes.UNREACHABLE: 409,
    codes.NO_MODEL: 409,
    codes.IMAGES_UNSUPPORTED: 409,
    codes.STRUCTURED_UNSUPPORTED: 409,
    codes.LOGIN_NOT_APPLICABLE: 409,
    codes.LOGIN_NOT_SUPPORTED: 409,
    codes.LOGIN_IN_PROGRESS: 409,
    codes.LOGIN_FAILED: 409,
    codes.LOGIN_PATH_UNSAFE: 409,
    codes.LOGIN_ROOT_MISSING: 409,
    codes.LOGIN_USER_MISMATCH: 409,
}

_INVALID_IMAGE_DETAIL = (
    "Invalid image: PNG, JPEG, GIF or WebP, up to 20 images, 8 MiB each, 16 MiB in total"
)

_LLM_DETAILS = {
    codes.AI_OFF: "LLM features are disabled",
    codes.RULES_NOT_DELIVERED: "Could not deliver LLM rules in the required location",
    codes.MOUTH_NOT_FOUND: "Unknown LLM",
    codes.MODEL_NOT_ALLOWED: "Selected model is unavailable",
    codes.INVALID_USER_ID: "Invalid user number",
    codes.BACKEND_UNAVAILABLE: "LLM is not configured",
    codes.NO_KEY: "LLM is not configured",
    codes.KEY_ENV_MISSING: "LLM is not configured",
    codes.LOGIN_HANDLE_CLOSED: "Login handle not found",
    codes.LOGIN_TIMEOUT: "Login timed out",
    codes.COMMANDS_BUSY: "The AI is busy right now. Please wait a moment and send it again.",
    llm_registry.LOGIN_BUSY: "Too many pending login completions",
    codes.INPUT_TOO_LARGE: "The input is too long for the model",
    codes.CONTEXT_TOO_LARGE: "LLM input is too large",
    codes.LOGIN_CODE_INVALID: "Invalid login request",
    codes.IMAGE_TYPE_UNSUPPORTED: _INVALID_IMAGE_DETAIL,
    llm_registry.IMAGES_REQUIRED: "Select at least one image",
    llm_registry.ACCOUNT_DELETING: "Account deletion is in progress",
    codes.IMAGES_TOO_MANY: _INVALID_IMAGE_DETAIL,
    codes.IMAGE_TOO_LARGE: _INVALID_IMAGE_DETAIL,
}


@app.exception_handler(LLMError)
@app.exception_handler(login.LoginError)
@app.exception_handler(ConfigError)
async def llm_error_response(request: Request, exc):
    code = exc.code
    status = _LLM_HTTP_STATUS.get(code, 502)
    detail = getattr(exc, "detail", None) or _LLM_DETAILS.get(code)
    if detail is None:
        if isinstance(exc, login.LoginError):
            detail = "LLM login failed"
        elif status == 409:
            detail = "Selected LLM is unavailable"
        elif re.fullmatch(r"http_[0-9]{3}", code):
            detail = f"LLM error: the model server returned status {code[5:]}"
        else:
            detail = "LLM request failed"
    return JSONResponse(status_code=status, content={"detail": detail, "code": code, "args": exc.args_})


async def _llm_user(request: Request) -> User:
    user = await auth.require_auth(request)
    if not llm_registry.valid_public_id(user.public_id):
        raise LLMError(codes.INVALID_USER_ID)
    return user


async def _verify_llm_account(request, public_id):
    # Recheck the same login after admission. A reset followed by password
    # setup must not let a request from a revoked session recreate the home.
    try:
        if (await auth.require_auth(request)).public_id == public_id:
            return
    except SQLAlchemyError:
        logger.error("llm_account_check_failed user=%s", public_id[:8])
        raise LLMError(codes.BACKEND_ERROR) from None
    raise HTTPException(status_code=401, detail="Authentication required")


@app.get("/api/llm/status")
async def llm_status(request: Request):
    user = await _llm_user(request)
    code = llm_registry.state()["code"]
    if code == codes.AI_OFF:
        return {"enabled": False, "reason": code}
    rows = await llm_registry.choices(user.public_id, notices=True, verify_user=partial(_verify_llm_account, request))
    return {
        "enabled": any(row["available"] for row in rows),
        "reason": next((row["reason"]["code"] for row in rows if row["reason"]), None),
    }


class LLMChoiceRequest(BaseModel):
    id: str


class LLMModelChoiceRequest(BaseModel):
    mouth_id: str
    model: Any


@app.get("/api/llm/choices")
async def llm_choices(request: Request, notices: Optional[str] = None):
    user = await _llm_user(request)
    rows = await llm_registry.choices(user.public_id, notices=notices == "1", verify_user=partial(_verify_llm_account, request))
    models_selected = await auth.db_manager.llm_models_selected(user.public_id)
    return {"state": llm_registry.state(), "choices": rows, "selected": user.llm_choice,
            "models_selected": models_selected}


@app.put("/api/llm/choice")
async def llm_choice(req: LLMChoiceRequest, request: Request):
    user = await _llm_user(request)
    rows = await llm_registry.choices(user.public_id, notices=True, verify_user=partial(_verify_llm_account, request))
    row = next((row for row in rows if row["id"] == req.id), None)
    if row is None:
        raise LLMError(codes.MOUTH_NOT_FOUND)
    if not row["available"]:
        raise LLMError(row["reason"]["code"], row["reason"]["args"])
    async with auth.db_manager.get_session() as db:
        result = await db.execute(
            update(User).where(User.public_id == user.public_id).values(llm_choice=row["id"])
        )
        if result.rowcount != 1:
            raise HTTPException(status_code=401, detail="Authentication required")
    return {"selected": row["id"]}


@app.put("/api/llm/model")
async def llm_model_choice(req: LLMModelChoiceRequest, request: Request):
    user = await _llm_user(request)
    rows = await llm_registry.choices(user.public_id, notices=True, verify_user=partial(_verify_llm_account, request))
    row = next((row for row in rows if row["id"] == req.mouth_id), None)
    if row is None:
        raise LLMError(codes.MOUTH_NOT_FOUND)
    llm_registry.validate_model_choice(row, req.model)
    if not row["available"]:
        raise LLMError(row["reason"]["code"], row["reason"]["args"])
    if not await auth.db_manager.set_llm_model(user.public_id, row["id"], req.model):
        raise HTTPException(status_code=401, detail="Authentication required")
    return {"mouth_id": row["id"], "model": req.model}


class LLMLoginStartRequest(BaseModel):
    mouth_id: str


@app.get("/api/llm/login/state")
async def llm_login_state(request: Request, mouth_id: str):
    user = await _llm_user(request)
    result = await llm_registry.login_state(user.public_id, mouth_id, verify_user=partial(_verify_llm_account, request))
    result["ever_logged_in"] = await auth.db_manager.llm_login_history(
        user.public_id, mouth_id, logged_in=result["status"] == "logged_in",
    )
    return JSONResponse(result, headers={"Cache-Control": "no-store"})


@app.post("/api/llm/login/start")
async def llm_login_start(req: LLMLoginStartRequest, request: Request):
    user = await _llm_user(request)
    result = await llm_registry.login_start(user.public_id, req.mouth_id, verify_user=partial(_verify_llm_account, request))
    return JSONResponse(result, headers={"Cache-Control": "no-store"})


async def _complete_login(request: Request, *, finishing):
    user = await _llm_user(request)
    # Keep submitted codes out of request-validation responses.
    try:
        body = await request.json()
    except ValueError:
        body = None
    token = body.get("handle") if isinstance(body, dict) else None
    code = body.get("code") if finishing and isinstance(body, dict) else None
    if not isinstance(token, str) or (code is not None and not isinstance(code, str)):
        raise LLMError(codes.LOGIN_CODE_INVALID)
    await _verify_llm_account(request, user.public_id)
    if finishing:
        return llm_registry.login_begin_finish(
            user.public_id, token, code, record_login=auth.db_manager.record_llm_login_from_worker,
        )
    await llm_registry.cancel_login(user.public_id, token)
    return {"code": None, "args": {}}


@app.post("/api/llm/login/finish", status_code=202)
async def llm_login_finish(request: Request):
    return await _complete_login(request, finishing=True)


@app.get("/api/llm/login/result")
async def llm_login_result(request: Request, handle: str):
    user = await _llm_user(request)
    result = await llm_registry.login_progress(
        user.public_id, handle, record_login=auth.db_manager.record_llm_login_from_worker,
    )
    return JSONResponse(result, headers={"Cache-Control": "no-store"})


@app.post("/api/llm/login/cancel")
async def llm_login_cancel(request: Request):
    return await _complete_login(request, finishing=False)


def _validate_image_list(value):
    if isinstance(value, list):
        for image in value:
            if not isinstance(image, str):
                raise ValueError("images must be a list of strings")
    return value


class LLMAskRequest(BaseModel):
    """Request body for asking the vision model about one or more images."""
    question: str
    images: List[str] = []
    model: Optional[str] = None       # accepted for compatibility
    ui_lang: Optional[str] = None

    _validate_images = field_validator("images", mode="before")(_validate_image_list)


async def _run_llm(user, prompt, images, *, request, lang, slot, schema=None, require_images=False):
    try:
        models_selected = await auth.db_manager.llm_models_selected(user.public_id)
        return await llm_registry.chat(
            user.llm_choice, user.public_id, prompt, images,
            lang=lang, models_selected=models_selected, schema=schema, require_images=require_images,
            verify_user=partial(_verify_llm_account, request), slot=slot,
        )
    except (LLMError, ConfigError, HTTPException):
        raise
    except Exception as exc:
        logger.error("LLM request failed: %s", type(exc).__name__)
        raise LLMError(codes.BACKEND_ERROR) from None


class LLMBodyRoute(APIRoute):
    """Authenticate, budget the body as it arrives, and admit the work."""

    def get_route_handler(self):
        handle = super().get_route_handler()

        async def read_body(request, slot, user):
            chunks = []
            element_count = 0
            async for chunk in request.stream():
                element_count += chunk.count(b",") + chunk.count(b"[") + chunk.count(b"{")
                if element_count > request_limits.LLM_BODY_ELEMENT_LIMIT:
                    raise request_limits.CodedHTTPError(
                        413, *request_limits.limit_error("llm", 413, request_limits.LLM_BODY_ELEMENT_LIMIT),
                        limit_name="llm_body_elements",
                    )
                if not slot.add_bytes(len(chunk)):
                    request_limits.note_limit("ask_busy", user)
                    raise LLMError(codes.COMMANDS_BUSY)
                chunks.append(chunk)
            # Cache the body as Request.body() does so FastAPI can parse it.
            request._body = b"".join(chunks)

        async def authenticated_handler(request: Request):
            user = await _llm_user(request)
            request.state.limit_user = user.public_id
            token = await llm_registry.take_ask_slot(user.public_id)
            try:
                request.state.ask_slot = token
                try:
                    await asyncio.wait_for(
                        read_body(request, token, user.public_id), request_limits.LLM_BODY_SECONDS,
                    )
                except TimeoutError:
                    raise request_limits.CodedHTTPError(
                        408, *request_limits.limit_error("llm", 408, request_limits.LLM_BODY_LIMIT),
                        limit_name="llm_body_timeout",
                    ) from None
                except ClientDisconnect:
                    raise HTTPException(400, detail="There was an error parsing the body") from None
                await token.take_total()
                return await handle(request)
            finally:
                if not token.handed_over:
                    token.release()

        return authenticated_handler


llm_body_router = APIRouter(route_class=LLMBodyRoute)


@llm_body_router.post("/api/llm/ask")
async def llm_ask(req: LLMAskRequest, request: Request):
    """Ask the account's selected vision LLM about the supplied images."""
    user = await _llm_user(request)
    lang = llm_registry.request_language(None, req.ui_lang)
    answer, meta = await _run_llm(
        user, req.question, req.images, request=request, lang=lang, slot=request.state.ask_slot,
    )
    return {"answer": answer, **meta}


class LLMExtractRequest(BaseModel):
    """Request body for extracting structured experiment data from image(s)."""
    images: List[str] = []            # base64-encoded image data (no data: prefix)
    model: Optional[str] = None       # accepted for compatibility
    # Output language for free-text fields: "ja" | "en", or None to keep the
    # note's original language (pure transcription). Anything else is ignored.
    language: Optional[str] = None
    ui_lang: Optional[str] = None

    _validate_images = field_validator("images", mode="before")(_validate_image_list)


# Appended to EXTRACT_PROMPT when the user asks for a specific output language.
# Verbatim transcription is still requested; only the language of the written
# fields changes (the original text stays available in the photo).
EXTRACT_LANGUAGE_HINTS = {
    "ja": "Write all free-text fields (title, body, results, conditions, amounts, tags) in Japanese, translating where the note is in another language.",
    "en": "Write all free-text fields (title, body, results, conditions, amounts, tags) in English, translating where the note is in another language.",
}


def extract_prompt_for(language: Optional[str]) -> str:
    """EXTRACT_PROMPT, plus the output-language instruction when one is requested."""
    hint = EXTRACT_LANGUAGE_HINTS.get(language or "")
    return EXTRACT_PROMPT + (" " + hint if hint else "")


# Prompt asking the vision model to return structured experiment-note data.
# The note's original language is preserved in free-text fields.
EXTRACT_PROMPT = (
    "You are reading a photographed experiment note (may be handwritten). "
    "Extract structured data and return ONLY valid JSON with exactly this shape "
    "(use null or empty list/object when unknown):\n"
    "{\n"
    '  "title": "string or null",\n'
    '  "date": "YYYY-MM-DD or null",\n'
    '  "body": "string or null (main description)",\n'
    '  "reagents": [{"name": "string", "amount": "string or null", "cas_number": "string or null"}],\n'
    '  "instruments": [{"name": "string", "model": "string or null"}],\n'
    '  "conditions": {"temperature": "string or null", "time": "string or null", "other": "string or null"},\n'
    '  "results": "string or null",\n'
    '  "tags": ["string"]\n'
    "}\n"
    "IMPORTANT: Always transcribe ALL text you can read (printed OR handwritten) "
    "into the 'body' field, even if you cannot determine the other fields. The "
    "'body' field is a best-effort transcription and should rarely be empty when "
    "any text is visible. Fill the other structured fields only when they are "
    "clearly present; do not invent them. Preserve the note's original language."
)


@llm_body_router.post("/api/llm/extract")
async def llm_extract(req: LLMExtractRequest, request: Request):
    """Extract structured experiment-note data from the supplied images."""
    user = await _llm_user(request)
    lang = llm_registry.request_language(req.language, req.ui_lang)
    data, meta = await _run_llm(
        user, extract_prompt_for(req.language), req.images, request=request, lang=lang, require_images=True,
        slot=request.state.ask_slot, schema={"type": "object"},
    )
    return {"data": data, **meta}


app.include_router(llm_body_router)


# Frontend serving routes - MUST be defined after API routes
@app.get("/")
async def serve_frontend():
    """Serve React frontend application."""
    index_file = FRONTEND_DIST / "index.html"
    if index_file.exists():
        # index.html must never be served from a stale browser cache: it names
        # the hashed asset bundle, so an old copy would keep loading old code
        # after an upgrade. Hashed assets under /assets stay cacheable.
        return FileResponse(str(index_file), headers={"Cache-Control": "no-cache"})
    else:
        # Fallback to API info if frontend not built
        return {
            "service": "BenchLens",
            "description": "Backend service for mobile application",
            "version": "1.0.0",
            "note": "Frontend not built. Run 'npm run build' in frontend/",
            "endpoints": {
                "health": "/health",
                "api": "/api",
                "elabftw": "/api/elabftw"
            }
        }


@app.get("/{full_path:path}")
async def serve_frontend_routes(full_path: str):
    """
    Serve the React frontend for all non-API routes (single-page app fallback).
    """
    # Skip API routes
    if full_path.startswith("api/") or full_path.startswith("health"):
        raise HTTPException(status_code=404, detail="API endpoint not found")

    # Static files at the dist root (manifest.json, icons, ...) are served
    # as-is; only unknown paths fall through to index.html. Guard against
    # path traversal by resolving inside FRONTEND_DIST.
    if FRONTEND_DIST.exists():
        candidate = (FRONTEND_DIST / full_path).resolve()
        if (
            candidate.is_file()
            and FRONTEND_DIST.resolve() in candidate.parents
        ):
            return FileResponse(str(candidate))

    # Serve index.html for all other routes (SPA fallback)
    index_file = FRONTEND_DIST / "index.html"
    if index_file.exists():
        # index.html must never be served from a stale browser cache: it names
        # the hashed asset bundle, so an old copy would keep loading old code
        # after an upgrade. Hashed assets under /assets stay cacheable.
        return FileResponse(str(index_file), headers={"Cache-Control": "no-cache"})
    else:
        raise HTTPException(status_code=404, detail="Frontend not found")


@app.on_event("startup")
async def startup_event():
    """
    Log startup information and validate configuration.
    
    Probes the optional eLabFTW proxy target before completing startup. Uses exponential backoff for dependency checks.
    """
    logger.info("=" * 60)
    llm_registry.open_logins()
    logger.info("BenchLens backend starting...")
    logger.info("=" * 60)
    
    # Log configuration (without exposing secrets)
    logger.info(f"JWT Secret configured: {bool(settings.jwt_secret)}")
    logger.info(f"Fixed eLabFTW URL: {settings.elabftw_url or '(not configured)'}")
    
    # JWT_SECRET was already validated at import time (_validate_secret).
    logger.info("Configuration validation passed")
    
    # Probe optional dependencies. Like the LLM backend, the fixed-URL
    # eLabFTW proxy is treated as equipment that may be absent:
    # users can still connect to any eLabFTW server from the connect UI,
    # so an unreachable proxy target must not prevent startup.
    logger.info("-" * 60)
    logger.info("Probing proxy targets (optional)...")
    logger.info("-" * 60)

    max_startup_retries = 3
    initial_delay = 2.0

    async def probe_dependency(name: str, client: ServiceClient, health_path: str) -> bool:
        for attempt in range(max_startup_retries):
            try:
                if await client.check_health(health_path=health_path):
                    logger.info(f"✓ {name} is available and healthy")
                    return True
            except Exception as e:
                logger.debug(f"{name} check error: {str(e)}")
            if attempt < max_startup_retries - 1:
                delay = initial_delay * (1.5 ** attempt)
                logger.warning(f"✗ {name} not ready (attempt {attempt + 1}/{max_startup_retries})")
                await asyncio.sleep(delay)
        logger.warning(f"✗ {name} proxy target is unreachable - continuing without it")
        return False

    if elabftw_client is not None:
        elabftw_available = await probe_dependency("eLabFTW", elabftw_client, "/")
        elabftw_state = "up" if elabftw_available else "down"
    else:
        elabftw_state = "not configured (profiles only)"

    logger.info("-" * 60)
    logger.info(f"Fixed eLabFTW proxy target: {elabftw_state}")
    logger.info("=" * 60)
    app.state.recovery = await RecoveryListener.start(DATABASE_PATH)
    logger.info("BenchLens backend started successfully")
    logger.info("=" * 60)


@app.on_event("shutdown")
async def shutdown_event():
    """
    Clean up resources on shutdown.
    
    Closes HTTP client connections to dependent services.
    """
    logger.info("BenchLens backend shutting down...")

    recovery = getattr(app.state, "recovery", None)
    if recovery is not None:
        await recovery.stop_accepting()
    try:
        await llm_registry.cancel_all_logins()
    finally:
        if recovery is not None:
            recovery.release()
            app.state.recovery = None

    # Close service clients
    if elabftw_client is not None:
        await elabftw_client.close()
    
    logger.info("BenchLens backend stopped")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8081, loop="asyncio", http="h11")
