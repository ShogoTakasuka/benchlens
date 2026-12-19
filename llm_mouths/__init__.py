"""Account-login command mouths, with optional API and local mouths."""
from ._version import __version__
from .config import ConfigError, load_config, load_registry, load_config_from_env, validate_config, validate_id, DEFAULTS_UNSET

from .base import Backend, Cancel, Chunk, Document, Image, LLMRequest, Message, make_rules, pick_task_model
from .claude_cli import ClaudeCliBackend
from .codex_cli import CodexCliBackend
from .fake import FakeBackend
from .gemini import GeminiBackend
from .ollama import OllamaBackend
from .openai_api import OpenAIBackend
from .anthropic_api import AnthropicBackend
from .cli_common import RETIRED_LOGIN_MESSAGE, retired_executable_reason

TYPES = {"ollama": OllamaBackend, "claude": ClaudeCliBackend, "gemini-api": GeminiBackend,
         "chatgpt": CodexCliBackend,
         "openai-api": OpenAIBackend, "anthropic-api": AnthropicBackend}

from . import codes
from .config import RETIRED_KINDS as RETIRED_TYPES


class Registry:
    def __init__(self, config=None, *, defaults=DEFAULTS_UNSET, search_paths=(), openers=None, probe_clients=False, login_runner=None):
        if config is None:
            config = {"version": 1, "mouths": []}
        self.config = validate_config(config, defaults=defaults)
        self.login_root = self.config.get("login_root")
        self.default = self.config.get("default")
        self.backends = {}
        for original in self.config["mouths"]:
            from copy import deepcopy
            s = deepcopy(original)
            bid, kind = s["id"], s["kind"]
            if kind in ("claude", "chatgpt") and retired_executable_reason(s.get("executable")):
                raise ConfigError("retired executable: " + RETIRED_LOGIN_MESSAGE,
                                  code=codes.RETIRED_KIND, args_={"field": "executable"},
                                  fix="claude または codex の実行ファイルを指定する", fix_en='Specify a claude or codex executable')
            if s.get("enabled", True) is False:
                continue
            if kind not in TYPES:
                raise ConfigError("この種類の口の実装が無い", code=codes.KIND_UNIMPLEMENTED,
                                  args_={"kind": kind},
                                  fix="実装のある種類の口を設定する", fix_en='Configure an implemented mouth kind')
            s.setdefault("search_paths", search_paths)
            if kind in ("claude", "chatgpt"):
                s["login_root"] = self.login_root
                for field in ("max_commands_per_login", "max_commands_total"):
                    if field in self.config:
                        s[field] = self.config[field]
            s["config_version"] = self.config["version"]
            cls = TYPES[kind]
            kw = {"opener": openers[bid]} if openers and bid in openers and kind in ("ollama", "gemini-api", "openai-api", "anthropic-api") else {}
            try:
                self.backends[bid] = cls(bid, s.get("label", bid), s, **kw)
                self.backends[bid].login_runner = login_runner
            except (ValueError, TypeError, AttributeError):
                raise ConfigError("口の設定の値が不正", args_={},
                                  fix="口の設定の値の型を直す", fix_en='Correct the value types in the mouth configuration') from None

        if probe_clients:
            self.probe_clients()

    def probe_clients(self):
        for backend in self.backends.values():
            backend.probe_clients()

    def get(self, bid):
        return self.backends.get(bid)

    def infos(self):
        return [b.info() for b in self.backends.values()]

    def choices(self, user=None, *, notices=False):
        from .login import validate_user
        if user is not None:
            validate_user(user)
        rows = []
        for backend in self.backends.values():
            reason = backend.availability(user)
            notice = None
            if notices and reason is None and backend.mouth_kind == "ollama":
                reason, notice = backend.list_status()
            rows.append({"id": backend.id, "label": backend.label, "kind": backend.mouth_kind,
                         "external": backend.external, "rules_placement": backend.rules_placement,
                         "images": backend.can_images(),
                         "available": reason is None, "reason": reason, "notice": notice,
                         "model": pick_task_model(backend.cfg, "chat"), "default": backend.id == self.default,
                         "models": list(backend.cfg.get("model_choices",
                                       [backend.cfg["model"]] if backend.cfg.get("model") else [])),
                         "default_model": backend.cfg.get("model"),
                         "image_limits": backend.image_limits(), "structured": backend.structured()})
        return rows

    def state(self):
        return {"code": None if self.backends else codes.AI_OFF, "args": {}}

    def stream(self, mouth_id, request, cancel, user=None):
        validate_id(mouth_id)
        request.validate_rules()
        backend = self.get(mouth_id)
        if backend is None:
            from .login import validate_user
            if user is not None:
                validate_user(user)
            # An absent mouth has no executable or model to query.
            import time
            started = time.monotonic()
            spec = next((m for m in self.config["mouths"] if m["id"] == mouth_id), {})
            missing = Backend(mouth_id, spec.get("label", mouth_id),
                              {**spec, "kind": spec.get("kind", ""), "config_version": self.config["version"]})
            mi = missing.safe_model_info(pick_task_model(spec, request.task))
            record = missing.mouth_record(request, mi, user, started)
            if request.temperature is not None:
                record["temperature_applied"] = False
            yield Chunk("error", code=codes.MOUTH_NOT_FOUND, meta={"args": {}, "mouth": record})
            return
        yield from backend.stream(request, cancel, user=user)
