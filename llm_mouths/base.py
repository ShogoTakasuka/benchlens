"""The one shape every LLM mouth (backend) has.

    backend.stream(request, cancel) -> iterator of Chunk
        Chunk.kind == "text"      a piece of the answer
        Chunk.kind == "thinking"  a piece of the model's thinking (shown as a stage, not as the answer)
        Chunk.kind == "done"      end; meta has the model name actually used and usage when known
        Chunk.kind == "error"     failure; code is a short machine word, text is the message for people
    backend.info() answers what it is and what it can do (external?, reads images?, models, which login location it uses).

Promises to the caller:
  * Texts for people have no path or URL from the settings: info()["blocked"], info()["note"] and an error chunk's text are short
    and may be shown to anyone. The detailed text (info()["blocked_detail"], ["note_detail"], an error chunk's meta["detail"])
    is for the operator only.
  * `system` (the application instruction, with the component-added rules prefix) may travel as a command-line argument: the `claude`
    mouth passes it with `--system-prompt` (visible in `ps`). So the caller must never put a user's input, an LLM's output
    or text taken out of a document into `system`. Those go in `messages` and `documents`, which travel through standard input.
  * If an "error" chunk follows "text" chunks, the text so far is NOT the reply: do not adopt it and do not save it
    (for example the `claude` mouth shows text as it arrives and may later find that a tool was used: code "tool_attempted").
    Only a stream that ends with "done" has a reply.
  * `rules` must be made with `make_rules(text, version)` (or carry the same three fields): a request whose rules lack a
    version or whose sha256 does not match the UTF-8 text is refused by every mouth. HTTP mouths default to rules before
    the last user turn and can select system in configuration; Claude keeps them in system; ChatGPT keeps them at the start of stdin
    (inside the instructions heading when assembling history or attachments).
"""

from . import codes
from .redaction import scrub, scrub_record

from dataclasses import dataclass, field
from urllib.parse import unquote, urlsplit
from copy import copy, deepcopy
import hashlib
import ipaddress
import json
import math
import re
from .headings import text as heading
import os
import tempfile
import unicodedata
import time

from ._version import __version__



@dataclass
class Image:
    mime: str
    data: bytes
    name: str = ""


@dataclass
class Message:
    role: str            # "user" | "assistant"
    text: str


@dataclass
class Document:
    name: str
    text: str


def make_rules(text, version, lang=None):
    """The `rules` dict of a request: the application's exact text, its version and the sha256 (UTF-8) of the text."""
    if lang is not None and not isinstance(lang, str):
        raise TypeError("lang は文字列で渡す")
    rules = {"text": text, "version": version, "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest()}
    if lang is not None:
        rules["lang"] = lang
    return rules


def rules_problem(rules):
    """None, or why the rules cannot be accepted."""
    if not isinstance(rules, dict):
        return "rules は text・version・sha256 の辞書で渡す"
    if "lang" in rules and not isinstance(rules["lang"], str):
        return "共通の決まり事の lang は文字列で渡す"
    text, version, digest = rules.get("text"), rules.get("version"), rules.get("sha256")
    if not isinstance(text, str) or not text.strip():
        return "共通の決まり事の text が空"
    if not isinstance(version, str) or not version.strip():
        return "共通の決まり事に version が無い"
    if not isinstance(digest, str) or digest != hashlib.sha256(text.encode("utf-8")).hexdigest():
        return "共通の決まり事の sha256 が text(UTF-8)と合わない、または無い"
    return None


RULES_SEPARATOR = "\n\n---\n\n"


@dataclass
class LLMRequest:
    system: str
    messages: list
    rules: dict                                    # exact text, version and sha256 supplied by the application
    documents: list = field(default_factory=list)   # attachments turned into text
    images: list = field(default_factory=list)      # Image, for the last user turn
    task: str = "chat"                              # arbitrary application task name
    schema: dict = None                             # JSON Schema of the answer, for the mouths that can constrain it
    hidden: bool = False                            # a round whose text is not the reply (a table, a proposal): shown as progress only
    label: str = ""                                 # what the screen says while this round runs
    prompt_info: dict = None                        # version and hash of the instruction text of this round
    timeout: float = None
    temperature: float = None
    lang: str = None                                # required at execution; ja or en
    model: str = None                               # optional configured model selection

    def __post_init__(self):
        text = self.rules.get("text") if isinstance(self.rules, dict) else None
        if isinstance(text, str):             # a damaged rules value is refused by validate_rules, not here
            prefix = self.rules_prefix
            if not self.system.startswith(prefix):
                self.system = prefix + self.system

    @property
    def rules_prefix(self):
        """Exact rules and separator, shared by every transport."""
        return self.rules["text"] + RULES_SEPARATOR

    @property
    def app_system(self):
        """Application system without the component-added rules prefix."""
        self.validate_rules()
        return self.system[len(self.rules_prefix):]

    @property
    def last_user_index(self):
        return next((i for i in range(len(self.messages) - 1, -1, -1)
                     if self.messages[i].role == "user"), None)

    def http_message_text(self, index):
        text = self.messages[index].text
        return self.rules_prefix + text if index == self.last_user_index else text

    @property
    def rules_info(self):
        return {k: self.rules[k] for k in ("version", "sha256")}

    def validate_rules(self):
        problem = rules_problem(self.rules)
        if problem:
            raise ValueError("共通の決まり事を確かめられない: " + problem)
        if not self.system.startswith(self.rules_prefix):
            raise ValueError("共通の決まり事が system の先頭に無い")


def strip_controls(value):
    """The value without control, format (zero-width) and line-separator characters."""
    return "".join(c for c in value if not unicodedata.category(c).startswith("C") and c not in "\u2028\u2029")


def clean_model(value):
    """Keep untrusted model names on one line, within 200 characters."""
    if not isinstance(value, str):
        return None
    return strip_controls(value)[:200] or None


def model_info(model, source="requested"):
    model = clean_model(model)
    return {"model": model, "model_source": source if model else "unknown"}


def pick_task_model(cfg, task):
    return cfg.get("models", {}).get(task) or cfg.get("model")


def validate_task_models(cfg):
    models = cfg.get("models", {})
    if not isinstance(models, dict):
        raise TypeError("models は作業名とモデル名の辞書で指定する")
    if any(not isinstance(k, str) or not isinstance(v, str) for k, v in models.items()):
        raise TypeError("models の値は文字列で指定する")


@dataclass
class Chunk:
    kind: str
    text: str = ""
    code: str = ""
    meta: dict = field(default_factory=dict)

    def __post_init__(self):
        if self.kind == "error":
            self.meta = dict(self.meta or {})
            self.meta.setdefault("args", {})


IMAGE_EXTENSIONS = {"image/png": "png", "image/jpeg": "jpg", "image/gif": "gif", "image/webp": "webp"}


def validate_images(images, enabled, limits):
    """Common preflight, before any command or API is invoked; return a safe error."""
    if not images:
        return None
    if not enabled:
        return Chunk("error", code=codes.IMAGES_UNSUPPORTED, meta={"args": {}})
    limits = limits or {}
    count = limits.get("max_count")
    if count is not None and len(images) > count:
        return Chunk("error", code=codes.IMAGES_TOO_MANY, meta={"args": {"count": len(images), "limit": count}})
    total = 0
    for image in images:
        data, mime = image.data, image.mime
        if not isinstance(data, bytes) or not isinstance(mime, str):
            return Chunk("error", code=codes.IMAGE_TYPE_UNSUPPORTED, meta={"args": {}})
        signatures = {"image/png": data.startswith(b"\x89PNG\r\n\x1a\n"),
                      "image/jpeg": data.startswith(b"\xff\xd8\xff"),
                      "image/gif": data.startswith((b"GIF87a", b"GIF89a")),
                      "image/webp": data.startswith(b"RIFF") and data[8:12] == b"WEBP"}
        if not signatures.get(mime, False) or (limits.get("mime_types") is not None and mime not in limits["mime_types"]):
            return Chunk("error", code=codes.IMAGE_TYPE_UNSUPPORTED, meta={"args": {}})
        size = len(data)
        total += size
        if limits.get("max_image_bytes") is not None and size > limits["max_image_bytes"]:
            return Chunk("error", code=codes.IMAGE_TOO_LARGE, meta={"args": {"bytes": size, "limit": limits["max_image_bytes"]}})
    if limits.get("max_total_bytes") is not None and total > limits["max_total_bytes"]:
        return Chunk("error", code=codes.IMAGE_TOO_LARGE, meta={"args": {"bytes": total, "limit": limits["max_total_bytes"]}})
    return None


def request_problem(req):
    if req.lang not in ("ja", "en"):
        return Chunk("error", code=codes.LANG_MISSING, meta={"args": {}})
    for field, code in (("timeout", codes.INVALID_TIMEOUT), ("temperature", codes.INVALID_TEMPERATURE)):
        value = getattr(req, field)
        if value is None:
            continue
        try:
            valid = type(value) in (int, float) and math.isfinite(value) and (value >= 0 if field == "temperature" else value > 0)
        except OverflowError:
            valid = False
        if not valid:
            return Chunk("error", code=code, meta={"args": {}})
    return None


class Cancel:
    """Stop signal. Backends register what to close so a blocked read ends at once."""

    def __init__(self):
        import threading
        self._ev, self._cbs, self._lock = threading.Event(), [], threading.Lock()

    def is_set(self):
        return self._ev.is_set()

    def set(self):
        with self._lock:
            self._ev.set()
            cbs, self._cbs = self._cbs, []
        for cb in cbs:
            try:
                cb()
            except Exception:
                pass

    def register(self, cb):
        with self._lock:
            if not self._ev.is_set():
                self._cbs.append(cb)
                return
        cb()

    def unregister(self, cb):
        """Release cleanup once its resource is no longer owned by the call."""
        with self._lock:
            self._cbs = [registered for registered in self._cbs if registered != cb]


def document_title(name):
    """An attachment's name on one line: a name with line breaks could otherwise start what looks like a new heading."""
    return re.sub(r"[\r\n\u2028\u2029\x0b\x0c\x85]+", " ", str(name))


def system_with_documents(req, rules_placement="before_question"):
    """HTTP system followed by attachments, with rules at the selected location."""
    parts = [req.app_system]
    if req.documents:
        parts.append("# " + heading("attachments", req.lang))
        for d in req.documents:
            parts.append(f"## {document_title(d.name)}\n{d.text}")
    system = "\n\n".join(p for p in parts if p)
    return req.rules_prefix + system if rules_placement == "system" else system


def http_rules_delivered(req, kind, body, rules_placement="before_question"):
    """Check the completed provider body before opening a connection."""
    if kind == "gemini-api":
        users = [m for m in body.get("contents", []) if m.get("role") == "user"]
        text = users[-1]["parts"][0].get("text", "") if users else ""
        system = body.get("systemInstruction", {}).get("parts", [])
        system = system[0].get("text", "") if system else ""
    else:
        users = [m for m in body.get("messages", []) if m.get("role") == "user"]
        text = users[-1].get("content", "") if users else ""
        if isinstance(text, list):
            text = text[0].get("text", "") if text else ""
        if kind == "anthropic-api":
            system = body.get("system", "")
        else:
            system = [m.get("content", "") for m in body.get("messages", []) if m.get("role") == "system"]
            system = system[0] if len(system) == 1 else "" if not system else None
    return (system == system_with_documents(req, rules_placement)
            and (system.startswith(req.rules_prefix) if rules_placement == "system"
                 else text.startswith(req.rules_prefix)))


# The most text of a structured (schema) reply that is joined and parsed as JSON.
MAX_STRUCTURED_REPLY_CHARS = 2 * 1024 * 1024


def url_credentials(url):
    """The user name and password written in a URL, and "user:password" as written (these are secrets)."""
    try:
        parts = urlsplit(url)
        user, password = parts.username, parts.password
    except ValueError:
        return ()
    found = [f"{user}:{password}"] if user and password else []
    found.extend(unquote(part) for part in (user, password) if part)
    return tuple(found)


def read_api_key(name, environ=None):
    """Read an API key from the environment variable `name` for use as an HTTP header value.

    A key often arrives with a newline at its end (a secret made from a file). Blanks around the key are
    removed. A key that still cannot be a header value (a blank, a control character or a non-ASCII
    character inside it, or nothing left) counts as not set: "" is returned and the caller reports the usual
    "key not set" code, with no text taken from the key.
    """
    key = (os.environ if environ is None else environ).get(name, "").strip()
    if not key or any(not 33 <= ord(char) <= 126 for char in key):
        return ""
    return key


def parse_reply_json(text):
    """Read one reply object, including a single fence or surrounding prose."""
    def reject_constant(value):
        raise ValueError("Non-finite JSON constant")

    decoder = json.JSONDecoder(parse_constant=reject_constant)
    candidate = text.strip()
    fence = re.fullmatch(r"```(?:json)?[ \t]*\r?\n(.*?)\r?\n```", candidate, re.S)
    candidates = [candidate]
    if fence:
        candidates.append(fence[1].strip())
    for value in candidates:
        try:
            parsed = decoder.decode(value)
        except ValueError:
            continue
        if not isinstance(parsed, dict):
            raise ValueError("Reply must be an object")
        return parsed
    start = candidate.find("{")
    if start >= 0:
        parsed, _ = decoder.raw_decode(candidate, start)
        if isinstance(parsed, dict):
            return parsed
    raise ValueError("Reply is not a JSON object")


TOKENS_PER_CHAR_ESTIMATE = 1.0   # an ESTIMATE, not measured: one character is counted as one token (the safe side)


def is_loopback(url):
    host = (urlsplit(url).hostname or "").lower()
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


class Backend:
    type = "base"
    kind = "local"
    external = False
    transport = "api"          # how the application reaches it: "api" (a web API), "command" (a child process logged in with an account), "fake"

    def __init__(self, id, label, cfg):
        self.id, self.label, self.cfg = id, label, cfg
        self.search_paths = cfg.get("search_paths", ())
        if not isinstance(self.search_paths, (list, tuple)) or any(
                not isinstance(path, (str, os.PathLike)) for path in self.search_paths):
            raise TypeError("search_paths は検索の場所の一覧で指定する")
        self._client = {"name": {"codex": "codex-cli", "gemini": "gemini-api"}.get(self.type, self.type),
                        "version": None, "version_taken": None}
        self._client_probed = False

    @property
    def exe(self):
        from .cli_common import resolve_executable
        return resolve_executable(self.cfg, self.type, self.search_paths)

    def executable_reason(self, short=False):
        """Why the command cannot be found. `short` has no path and may be shown to anyone; the other one is for the operator."""
        from .cli_common import retired_executable_reason
        exe = self.exe
        retired = retired_executable_reason(self.cfg.get("executable")) or retired_executable_reason(exe)
        if retired:
            return retired
        if exe:
            return None
        if short:
            return "選べない: コマンドが見つかりません"
        name = self.cfg.get("executable", self.type)
        paths = self.cfg.get("search_paths", self.search_paths)
        return scrub(f"選べない: 実行ファイル {name!r} が見つからない、または実行できない(検索の場所: {list(paths)!r})")

    def login_location(self):
        """Which login location the mouth uses, without the path itself: "per_user" or "not_applicable"."""
        return "not_applicable"

    def _diagnostic_secrets(self):
        # The raw value, whatever it holds: it is also removed from diagnostics in its escaped forms.
        key_name = self.cfg.get("api_key_env", getattr(self, "key_env", ""))
        raw = os.environ.get(key_name, "")
        # The key as sent (without surrounding blanks) and the credentials written in the base_url are secrets too.
        base_url = getattr(self, "base_url", "")
        return (raw, read_api_key(key_name), *url_credentials(base_url if isinstance(base_url, str) else ""))

    def api_key(self):
        """The key to send, or "" when none is usable (see read_api_key)."""
        return read_api_key(self.key_env)

    def scrub_diagnostic(self, text):
        return scrub(text, secrets=self._diagnostic_secrets())

    def reported_secret(self, value):
        """Match whole known secret values, never short incidental substrings."""
        if not isinstance(value, str):
            return False
        forms = (value, strip_controls(value))     # the raw value and the form that would be recorded
        return any(isinstance(secret, str) and len(secret) >= 8 and any(secret in form for form in forms)
                   for secret in self._diagnostic_secrets())

    def drop_reported_secrets(self, value):
        """(value without any text that holds a known secret, whether something was dropped). Strings that hold one
        become "" and a key that holds one is removed with its value; numbers and the rest stay."""
        if isinstance(value, str):
            return ("", True) if self.reported_secret(value) else (value, False)
        if isinstance(value, dict):
            out, hit = {}, False
            for key, item in value.items():
                if self.reported_secret(key):
                    hit = True
                    continue
                cleaned, found = self.drop_reported_secrets(item)
                out[key] = cleaned
                hit = hit or found
            return out, hit
        if isinstance(value, (list, tuple)):
            items = [self.drop_reported_secrets(item) for item in value]
            return [item for item, _ in items], any(found for _, found in items)
        return value, False

    def safe_model_info(self, model, source="requested"):
        if source == "reported" and self.reported_secret(model):
            return {**model_info(None), "_reported_model_dropped": True}
        return model_info(model, source)

    def call_model(self, req):
        return self.safe_model_info(self.chosen_model(req))

    def client_info(self):
        return dict(self._client)

    def probe_clients(self):
        """Take a single startup snapshot without invoking a model."""
        if self._client_probed:
            return
        self._client_probed = True
        version = None
        try:
            if self.type == "gemini-api":
                version = "v1beta"
            elif self.type == "ollama":
                import urllib.request
                from .http_common import response_json, MAX_VERSION_BYTES
                version = response_json(self.opener, urllib.request.Request(self.base_url + "/api/version"), 5,
                                        MAX_VERSION_BYTES).get("version")
            elif self.type in ("codex", "claude"):
                from .login import location_environment
                if not self.exe:
                    return
                with tempfile.TemporaryDirectory(prefix="llm-mouths-version-") as cwd:
                    os.mkdir(os.path.join(cwd, ".config"), mode=0o700)
                    extra = location_environment(self.mouth_kind, cwd, probe=True)
                    if self.mouth_kind == "claude":
                        os.mkdir(extra["ANTHROPIC_CONFIG_DIR"], mode=0o700)
                    from .cli_common import Child
                    with Child([self.exe, "--version"], "", timeout=5,
                               env=extra, name=self.type) as child:
                        if child.error:
                            return
                        output = b"".join(child.lines()).decode("utf-8", "replace")
                        code, _ = child.finish()
                        if code or child.timed_out:
                            return
                words = output.strip().split()
                if words:
                    version = words[-1] if self.type == "codex" else words[0]
        except Exception:
            version = None
        self._reported_version_dropped = self.reported_secret(version)
        version = None if self._reported_version_dropped else clean_model(version) if version else None
        self._client.update(version=version, version_taken="startup" if version else None)

    def can_images(self, task="chat"):
        return self.cfg.get("images", self.mouth_kind in ("claude", "chatgpt", "gemini-api"))

    def model_choice_problem(self, req):
        if req.model is None:
            return None
        allowed = self.cfg.get("model_choices", [self.cfg.get("model")])
        if not isinstance(req.model, str) or not req.model.strip() or req.model not in allowed:
            return Chunk("error", code=codes.MODEL_NOT_ALLOWED, meta={"args": {}})
        return None

    def chosen_model(self, req=None, *, task="chat", images=False):
        """One selection order for wire values and requested provenance."""
        if req is not None:
            if req.model is not None and self.model_choice_problem(req) is None:
                return req.model
            # A refused selection must never enter terminal error provenance.
            task, images = req.task, bool(req.images)
        return pick_task_model(self.cfg, "vision" if images else task)

    def request_model(self, req):
        return self.chosen_model(req)

    def request_timeout(self, req):
        values = [value for value in (req.timeout, self.cfg.get("timeout")) if value is not None]
        return min(values) if values else {"claude": 1800, "chatgpt": 900, "gemini-api": 600}.get(self.mouth_kind, 900)

    def context_tokens(self):
        """The known context limit in tokens, or None when no limit is defined."""
        return None

    def input_problem(self, req):
        limit = self.context_tokens()
        if limit is not None:
            size = len(system_with_documents(req)) + len(req.rules_prefix) + sum(len(m.text) for m in req.messages)
            if size * TOKENS_PER_CHAR_ESTIMATE > limit:
                return Chunk("error", code=codes.INPUT_TOO_LARGE, meta={"args": {"limit": limit}})
        return None

    @property
    def rules_placement(self):
        """Effective rules location, also recorded for fixed and unconfigured mouths."""
        if self.mouth_kind in ("ollama", "gemini-api", "openai-api", "anthropic-api"):
            return self.cfg.get("rules_placement", "before_question")
        return {"claude": "system", "chatgpt": "stdin_head"}.get(self.mouth_kind, "none")

    def rules_for_message(self, req, index):
        """Keep request messages intact when rules are sent through system."""
        if self.rules_placement == "system":
            return req.messages[index].text
        return req.http_message_text(index)

    def structured(self):
        return self.cfg.get("structured", self.mouth_kind in ("ollama", "gemini-api", "openai-api"))

    def blocked_reason(self, short=False):
        """None, or why this mouth must not be chosen at all. The detailed text (default) may hold paths and URLs from the
        settings and is for the operator; `short=True` (also `blocked_short()`) has none and may be shown to anyone."""
        return None

    def blocked_short(self):
        return self.blocked_reason(short=True)

    def _checked(self):
        """(ok, short note, detailed note). The short note has no path or URL."""
        return True, "", ""

    def check(self):
        """Cheap readiness check for the picker. Returns (ok, note) with the detailed note."""
        ok, _short, detail = self._checked()
        return ok, self.scrub_diagnostic(detail)

    def unavailable_chunk(self):
        """The error chunk for a mouth that cannot be chosen: a short text, the detailed reason in meta["detail"]. None if usable."""
        detail = self.blocked_reason()
        if not detail:
            return None
        return Chunk("error", f"{self.label} は{self.blocked_reason(short=True)}", codes.BACKEND_UNAVAILABLE, {"detail": detail})

    def info(self):
        ok, short_note, detail_note = self._checked()
        return {"id": self.id, "label": self.label, "type": self.type, "external": self.external,
                "transport": self.transport, "blocked": self.blocked_reason(short=True),
                "blocked_detail": self.scrub_diagnostic(self.blocked_reason()) if self.blocked_reason() else None,
                "images": self.can_images(), "available": ok, "note": short_note,
                "note_detail": self.scrub_diagnostic(detail_note),
                "models": self.models(), "login_home": self.login_location()}

    def models(self):
        return {task: pick_task_model(self.cfg, task)
                for task in dict.fromkeys(["chat", *self.cfg.get("models", {})])}

    @property
    def mouth_kind(self):
        return self.cfg.get("kind", {"codex": "chatgpt", "gemini": "gemini-api"}.get(self.type, self.type))

    def availability(self, user=None):
        from .config import validate_id
        validate_id(self.id)
        from . import login
        if user is not None:
            login.validate_user(user)
        def reason(code):
            return {"code": code, "args": {}}
        if self.mouth_kind in ("claude", "chatgpt"):
            if user is None or not self.cfg.get("login_root"):
                return reason(codes.NO_LOGIN_FOR_USER)
            # Validate containment even if the executable is missing.
            home = login.location(self.cfg, user, self.id)
            if not home.is_dir():
                return reason(codes.NO_LOGIN_FOR_USER)
            if self.executable_reason():
                return reason(codes.BACKEND_UNAVAILABLE)
            if self.mouth_kind == "chatgpt" and not self.confirmed:
                return reason(codes.NOT_CONFIRMED)
            cfg = {"version": 1, "login_root": self.cfg["login_root"],
                   "mouths": [{k: v for k, v in self.cfg.items() if k in ("executable", "search_paths")} | {"id": self.id, "kind": self.mouth_kind}]}
            return login.state(cfg, user, self.id, runner=getattr(self, "login_runner", None))["reason"]
        if self.mouth_kind in ("gemini-api", "ollama", "openai-api", "anthropic-api"):
            model = pick_task_model(self.cfg, "chat")
            if not model:
                return reason(codes.NO_MODEL)
        needs_key = self.mouth_kind in ("gemini-api", "anthropic-api") or (
            self.mouth_kind == "openai-api" and self.key_env)
        if needs_key and not self.api_key():
            return {"code": codes.KEY_ENV_MISSING, "args": {}}
        return None

    def image_limits(self):
        limits = {}
        if self.mouth_kind in ("claude", "chatgpt"):
            limits = {"max_count": 20, "max_image_bytes": 8 * 1024 * 1024, "max_total_bytes": 16 * 1024 * 1024,
                      "mime_types": ["image/png", "image/jpeg", "image/gif", "image/webp"]}
        limits.update(deepcopy(self.cfg.get("image_limits", {})))
        return limits or None

    def stream(self, req, cancel, user=None):
        from .config import validate_id
        validate_id(self.id)
        req.validate_rules()
        started = time.monotonic()
        mi = self.call_model(req)
        session_id = ""
        dropped = set()
        if user is not None:
            from .login import validate_user
            validate_user(user)
        backend = self
        problem = (request_problem(req) or self.model_choice_problem(req) or
                   (Chunk("error", code=codes.RULES_NOT_DELIVERED)
                    if self.mouth_kind in ("ollama", "gemini-api", "openai-api", "anthropic-api")
                    and (self.rules_placement == "before_question" or not req.messages or req.images)
                    and req.last_user_index is None else None) or validate_images(req.images, self.can_images(), self.image_limits())
                   or self.input_problem(req))
        if problem:
            chunks = [problem]
        elif self.mouth_kind in ("claude", "chatgpt"):
            from .login import environment, location
            reason = self.availability(user)
            if reason:
                meta = {"args": reason["args"]}
                if reason["code"] == codes.BACKEND_UNAVAILABLE:
                    meta["detail"] = self.blocked_reason()
                chunks = [Chunk("error", code=reason["code"], meta=meta)]
            else:
                backend = copy(self)
                backend._login_env = environment(self.mouth_kind, location(self.cfg, user, self.id, create=True))
                chunks = backend._stream(req, cancel, mi)
        else:
            reason = self.availability(user)
            chunks = ([Chunk("error", code=reason["code"], meta={"args": reason["args"]})]
                      if reason else self._stream(req, cancel, mi))
        answer, answered, too_big = [], 0, False
        try:
            for chunk in chunks:
                if req.schema is not None:
                    if chunk.kind == "text":
                        answered += len(chunk.text)
                        if answered > MAX_STRUCTURED_REPLY_CHARS:
                            # Stop here: the whole reply would be joined and parsed as JSON.
                            chunk = Chunk("error", code=codes.RESPONSE_TOO_LARGE,
                                          meta={"args": {"limit": MAX_STRUCTURED_REPLY_CHARS}})
                            too_big = True
                        else:
                            answer.append(chunk.text)
                    elif chunk.kind == "done":
                        reply = "".join(answer)
                        try:
                            parsed = parse_reply_json(reply)
                        except (ValueError, TypeError, RecursionError):
                            chunk = Chunk("error", code=codes.BAD_JSON,
                                          meta={**(chunk.meta or {}), "args": {},
                                                "reply_text": self.scrub_diagnostic(reply)})
                        else:
                            chunk.meta = {**(chunk.meta or {}), "parsed": parsed}
                if self.reported_secret((chunk.meta or {}).get("session_id")):
                    chunk.meta = {**chunk.meta, "session_id": ""}
                    session_id = ""
                    dropped.add("backend_session_id")
                session_id = (chunk.meta or {}).get("session_id") or session_id
                if chunk.kind in ("done", "error"):
                    chunk.meta = dict(chunk.meta or {})
                    for reported in ("usage", "finish", "finish_reason", "stop_reason"):
                        if reported in chunk.meta:       # chosen by the peer: the key it received may be echoed here
                            chunk.meta[reported], found = self.drop_reported_secrets(chunk.meta[reported])
                            if found:
                                dropped.add(reported)
                    mi.update(chunk.meta.get("model_info") or {})
                    mi.update(self.safe_model_info(mi.get("model"), mi.get("model_source", "unknown")))
                    if mi.pop("_reported_model_dropped", False):
                        dropped.add("model")
                        mi.update(self.call_model(req))
                    chunk.meta.update(model=mi["model"], model_info=dict(mi))
                    session_id = chunk.meta.get("session_id") or session_id
                    mouth = self.mouth_record(req, mi, user, started, session_id)
                    if (self.kind == "command" and getattr(self, "_reported_version_dropped", False)
                            or self.reported_secret(mouth["command_version"])):
                        mouth["command_version"] = ""
                        dropped.add("command_version")
                    if req.temperature is not None:
                        mouth["temperature_applied"] = self.mouth_kind in ("ollama", "gemini-api", "openai-api", "anthropic-api")
                    chunk.meta["mouth"] = mouth
                    secrets = self._diagnostic_secrets()
                    if "detail" in chunk.meta:
                        chunk.meta["detail"] = scrub_record(chunk.meta["detail"], secrets=secrets)
                    if dropped:
                        notices = [{"code": codes.REPORTED_VALUE_DROPPED, "args": {"field": field}}
                                   for field in sorted(dropped)]
                        previous = chunk.meta.get("detail")
                        chunk.meta["detail"] = ([previous] if previous is not None else []) + notices
                    if chunk.kind == "error":
                        chunk.text = scrub(chunk.text, secrets=secrets)
                yield chunk
                if too_big:
                    return
        finally:
            close = getattr(chunks, "close", None)
            if close:
                close()

    def mouth_record(self, req, mi, user, started, session_id=""):
        """The same provenance fields for successful calls and preflight refusals."""
        return {"mouth_id": self.id, "kind": self.mouth_kind, "label": self.label,
                "transport": self.kind, "model": mi["model"], "model_source": mi["model_source"],
                "command_version": (self.client_info()["version"] or "") if self.kind == "command" else "",
                "mouths_version": __version__, "rules_version": req.rules["version"],
                "rules_sha256": req.rules["sha256"], "elapsed_sec": time.monotonic() - started,
                "backend_session_id": session_id, "user": user,
                "config_version": self.cfg.get("config_version", 1),
                "rules_placement": self.rules_placement}

    def _stream(self, req, cancel, mi):
        raise NotImplementedError
