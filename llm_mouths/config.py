"""Versioned configuration shared by files and explicit environment mappings."""
from copy import deepcopy
import json
import math
import os
import re
import ssl
from urllib.parse import urlsplit
import unicodedata

from . import codes

KINDS = frozenset({"claude", "chatgpt", "gemini-api", "ollama", "openai-api", "anthropic-api"})
RETIRED_KINDS = frozenset({"agy", "antigravity", "gemini_agy"})
LEGACY_KINDS = {
    "codex": "chatgpt",
    "chatgpt_codex": "chatgpt",
    "gemini": "gemini-api",
    "openai": "openai-api"
}
LEGACY_KINDS_EN = {
    "codex": "Use chatgpt",
    "chatgpt_codex": "Use chatgpt",
    "gemini": "Use gemini-api",
    "openai": "Use openai-api"
}
TOP_KEYS = frozenset({"version", "login_root", "mouths", "default", "max_commands_per_login", "max_commands_total"})
MOUTH_KEYS = frozenset({"id", "kind", "label", "model", "models", "model_choices", "timeout", "enabled", "executable",
                        "search_paths", "base_url", "api_key_env", "images", "confirmed", "structured",
                        "image_limits", "external", "ca_file", "rules_placement"})
DEFAULTS_UNSET = object()

LEGACY_KEYS = {
    "defaults": "口とモデルは設定に書く",
    "task_fallback": "アプリが使いたい作業の名前を要求に付け、models に書く",
    "backends": "version: 1 と mouths の並びに直す",
    "type": "kind に直す",
    "json_schema": "structured に直す",
    "config_dir": "最上位の login_root に直す",
    "codex_home": "最上位の login_root に直す",
    "image_free_tasks": "廃止。口の images に直す。作業別の抑制はアプリで画像を要求に付けずに行う",
    "attachment_char_budget": "廃止。添付量はアプリで要求を組み立てる時に制限する",
    "input_token_factor": "廃止。入力の量の検査は口の既定を使う",
    "input_token_slack": "廃止。入力の量の検査は口の既定を使う",
    "disable_features": "廃止。道具を外す設定は口の既定を使う",
    "extra_args": "廃止。コマンドの引数は口の既定を使う"
}
LEGACY_KEYS_EN = {
    "defaults": "Put mouths and models in configuration",
    "task_fallback": "Attach the desired task name to the request and configure it in models",
    "backends": "Use version: 1 and a mouths list",
    "type": "Use kind",
    "json_schema": "Use structured",
    "config_dir": "Use top-level login_root",
    "codex_home": "Use top-level login_root",
    "image_free_tasks": "Removed. Use mouth images; applications omit images per task",
    "attachment_char_budget": "Removed. Applications bound attachments when building requests",
    "input_token_factor": "Removed. Use the mouth default input checks",
    "input_token_slack": "Removed. Use the mouth default input checks",
    "disable_features": "Removed. Use the mouth default tool safeguards",
    "extra_args": "Removed. Use the mouth default command arguments"
}
LEGACY_ENV = {
    "LLM_PROVIDER": "LLM_KIND に直す",
    "LLM_CLI_HOME": "LLM_LOGIN_ROOT に直す",
    "LLM_CLI_MODEL": "LLM_MODEL に直す",
    "LLM_ENABLED": "口を書かない、または enabled を false にする",
    "LLM_API_KEY": "鍵そのものを書かず LLM_API_KEY_ENV に鍵の入った環境変数の名前を書く"
}
LEGACY_ENV_EN = {
    "LLM_PROVIDER": "Use LLM_KIND",
    "LLM_CLI_HOME": "Use LLM_LOGIN_ROOT",
    "LLM_CLI_MODEL": "Use LLM_MODEL",
    "LLM_ENABLED": "Omit mouths or set enabled to false",
    "LLM_API_KEY": "Set LLM_API_KEY_ENV to the name of the environment variable containing the key, not the key itself"
}


class ConfigError(ValueError):
    """Safe machine-readable diagnosis plus a human-readable correction."""

    def __init__(self, message, *, code=codes.CONFIG_INVALID, args_=None, fix="設定の項目と値の型を直す", fix_en=None):
        self.code = code
        self.args_ = dict(args_ or {})
        self.fix = fix
        self.fix_en = fix_en
        super().__init__(f"{message}。直し方: {fix}")


def validate_id(value, *, user=False):
    """One case-sensitive path-component rule for users and mouths."""
    if not isinstance(value, str) or not re.fullmatch(r"[a-z0-9_-]{1,64}", value):
        raise ConfigError("利用者の id が不正" if user else "口の id が不正",
                          code=codes.INVALID_USER_ID if user else codes.CONFIG_INVALID,
                          fix="id は英字の小文字、数字と - _ の1〜64文字で渡す", fix_en='Use 1 to 64 lowercase letters, digits, hyphens or underscores for id')
    return value


def _error(code, field, fix, fix_en, *, mouth_id=None):
    field = "".join(c for c in str(field) if not unicodedata.category(c).startswith("C") and c not in "\u2028\u2029")[:64]
    args = {"field": field, "replacement": fix}
    if mouth_id is not None:
        args["mouth_id"] = mouth_id
    raise ConfigError(f"設定の {field} が不正", code=code, args_=args, fix=fix, fix_en=fix_en)


def _keys(value, allowed):
    for key in value:
        if key in LEGACY_KEYS:
            _error(codes.CONFIG_LEGACY_KEY, key, LEGACY_KEYS[key], LEGACY_KEYS_EN[key])
        if key not in allowed:
            _error(codes.CONFIG_UNKNOWN_KEY,
                   key,
                   "仕様の設定項目だけを書く", 'Use only documented configuration fields')


class _MouthConfig(dict):
    """Keep a validated TLS context outside the serializable settings."""

    def __deepcopy__(self, memo):
        copied = type(self)(deepcopy(dict(self), memo))
        copied._ca = getattr(self, "_ca", None)
        return copied


def ca_context(spec):
    """Validate a CA bundle once; retain its context with validated settings."""
    if "ca_file" not in spec:
        return None
    path = spec["ca_file"]
    kind = spec.get("kind")
    if (kind not in ("ollama", "gemini-api", "openai-api", "anthropic-api")
            or not isinstance(path, str) or not os.path.isabs(path)
            or urlsplit(spec.get("base_url", "http://127.0.0.1:11434" if kind == "ollama" else "https://default.invalid")).scheme.lower() == "http"):
        _error(codes.CONFIG_INVALID, "ca_file", "HTTP の口の HTTPS 接続に読める証明書の束の絶対パスを指定する", 'Specify an absolute path to a readable CA bundle for an HTTP mouth using HTTPS', mouth_id=spec.get("id"))
    cached = getattr(spec, "_ca", None)
    if cached is not None and cached[0] == path:
        return cached[1]
    try:
        return ssl.create_default_context(cafile=path)
    except (ssl.SSLError, OSError, ValueError):
        _error(codes.CONFIG_INVALID, "ca_file", "読める証明書の束の絶対パスを指定する", 'Specify an absolute path to a readable CA bundle', mouth_id=spec.get("id"))


def _model_name(value, field, bid):
    if (not isinstance(value, str) or not 1 <= len(value) <= 200
            or value.startswith("-")
            or any(c.isspace() or unicodedata.category(c).startswith("C") for c in value)):
        _error(codes.CONFIG_INVALID, field, "モデル名は空白・制御文字を含まず - で始まらない1〜200文字で指定する", 'Use a model name of 1 to 200 characters without whitespace or control characters, not starting with -', mouth_id=bid)


def _mouth(spec):
    if not isinstance(spec, dict):
        _error(codes.CONFIG_INVALID, "mouths", "口を辞書で指定する", 'Specify each mouth as a dictionary')
    bid = spec.get("id")
    if not isinstance(bid, str) or not bid.strip():
        _error(codes.CONFIG_REQUIRED, "id", "口の id を空でない文字列で書く", 'Specify a nonempty string for the mouth id')
    validate_id(bid)
    # A retired value is rejected even when it uses the retired field name.
    kind = spec.get("kind", spec.get("type"))
    if isinstance(kind, str) and kind.casefold() in RETIRED_KINDS:
        _error(codes.RETIRED_KIND, "kind", "廃止した口を削除する。Gemini は gemini-api を使う", 'Remove the retired mouth. Use gemini-api for Gemini')
    _keys(spec, MOUTH_KEYS | ({"num_ctx", "think"} if kind == "ollama" else set()))
    if isinstance(kind, str) and kind in LEGACY_KINDS:
        _error(codes.CONFIG_LEGACY_KIND, "kind", LEGACY_KINDS[kind] + " に直す", LEGACY_KINDS_EN[kind])
    elif not isinstance(kind, str) or kind not in KINDS:
        _error(codes.CONFIG_UNKNOWN_KIND, "kind", "kind を " + ", ".join(sorted(KINDS)) + " から選ぶ", "Choose kind from " + ", ".join(sorted(KINDS)))
    if "rules_placement" in spec:
        placement = spec["rules_placement"]
        if (kind not in ("ollama", "gemini-api", "openai-api", "anthropic-api")
                or not isinstance(placement, str) or placement not in ("before_question", "system")):
            _error(codes.CONFIG_INVALID, "rules_placement",
                   "HTTP の口だけに before_question または system を書く",
                   "Specify before_question or system only for HTTP mouths", mouth_id=bid)
    for key in ("label", "executable", "base_url", "api_key_env"):
        if key in spec and (not isinstance(spec[key], str) or not spec[key].strip()):
            _error(codes.CONFIG_INVALID, key, "空でない文字列で指定する", 'Specify a nonempty string')
    if "base_url" in spec and isinstance(spec["base_url"], str) and "@" in spec["base_url"]:
        # User name and password inside a base_url are removed from diagnostics by the way urllib reads them. A value with
        # an "@" that is read in no such way (so nothing could be removed) stops the start.
        try:
            readable = urlsplit(spec["base_url"]).username is not None
        except ValueError:
            readable = False
        if not readable:
            _error(codes.CONFIG_INVALID, "base_url", "「@」を含む base_url は、http://利用者名:パスワード@ホスト の形で書く",
                   'A base_url that contains "@" must be written as http://user:password@host', mouth_id=bid)
    if "api_key_env" in spec and not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", spec["api_key_env"]):
        _error(codes.CONFIG_INVALID, "api_key_env", "鍵ではなく環境変数の名前を書く", 'Specify an environment variable name, not a key')
    for key in ("enabled", "images", "confirmed", "structured", "external"):
        if key in spec and type(spec[key]) is not bool:
            _error(codes.CONFIG_INVALID, key, "true または false で指定する", 'Specify true or false')
    if "external" in spec and kind not in (None, "ollama", "openai-api"):
        _error(codes.CONFIG_INVALID, "external", "external は ollama と openai-api だけに書く", 'Specify external only for ollama and openai-api')
    if "timeout" in spec:
        value = spec["timeout"]
        if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
            _error(codes.CONFIG_INVALID, "timeout", "正の有限の秒数で指定する", 'Specify a positive finite number of seconds')
    for key in ("models",):
        if key in spec and (not isinstance(spec[key], dict) or any(
                not isinstance(k, str) or not isinstance(v, str) for k, v in spec[key].items())):
            _error(codes.CONFIG_INVALID, key, "作業名と文字列の辞書で指定する", 'Specify a dictionary mapping task names to strings', mouth_id=bid)
    if "model" in spec:
        _model_name(spec["model"], "model", bid)
    for name in spec.get("models", {}).values():
        _model_name(name, "models", bid)
    if "model_choices" in spec:
        choices = spec["model_choices"]
        if (not isinstance(choices, list) or not choices
                or any(not isinstance(name, str) or not name.strip() for name in choices)
                or len(set(choices)) != len(choices)):
            _error(codes.CONFIG_INVALID, "model_choices", "重複のない空でないモデル名の並びを1つ以上書く", 'Specify a nonempty list of unique nonempty model names', mouth_id=bid)
        for name in choices:
            _model_name(name, "model_choices", bid)
        if spec.get("model") not in choices:
            _error(codes.CONFIG_INVALID, "model", "model_choices に含まれる既定のモデルを書く", 'Specify a default model included in model_choices')
        if any(name not in choices for name in spec.get("models", {}).values()):
            _error(codes.CONFIG_INVALID, "models", "model_choices に含まれるモデルだけを書く", 'Use only models included in model_choices')
    if "search_paths" in spec and (not isinstance(spec["search_paths"], (list, tuple)) or any(
            not isinstance(p, str) for p in spec["search_paths"])):
        _error(codes.CONFIG_INVALID, "search_paths", "パスの文字列の並びで指定する", 'Specify a list of path strings')
    if "image_limits" in spec and not isinstance(spec["image_limits"], dict):
        _error(codes.CONFIG_INVALID, "image_limits", "画像の上限を辞書で指定する", 'Specify image limits as a dictionary')
    if "image_limits" in spec:
        limits = spec["image_limits"]
        allowed = {"max_count", "max_image_bytes", "max_total_bytes", "mime_types"}
        for key in limits:
            if key not in allowed:
                _error(codes.CONFIG_UNKNOWN_KEY, key, "画像上限の既知のキーだけを書く", 'Use only documented image limit keys')
        for key in allowed - {"mime_types"}:
            if key in limits and limits[key] is not None and (type(limits[key]) is not int or limits[key] < 0):
                _error(codes.CONFIG_INVALID, "image_limits", "画像の上限は0以上の整数で指定する", 'Specify nonnegative integers for image limits')
        if "mime_types" in limits and limits["mime_types"] is not None and (not isinstance(limits["mime_types"], list) or any(
                not isinstance(mime, str) or not mime for mime in limits["mime_types"])):
            _error(codes.CONFIG_INVALID, "image_limits", "mime_types は空でない文字列の並びで指定する", 'Specify mime_types as a list of nonempty strings')
    if "num_ctx" in spec and (type(spec["num_ctx"]) is not int or spec["num_ctx"] <= 0):
        _error(codes.CONFIG_INVALID, "num_ctx", "正の整数で指定する", 'Specify a positive integer')
    if "think" in spec and spec["think"] is not None and type(spec["think"]) is not bool:
        _error(codes.CONFIG_INVALID, "think", "true、false または null で指定する", 'Specify true, false or null')
    if kind == "anthropic-api" and not spec.get("api_key_env"):
        _error(codes.CONFIG_REQUIRED, "api_key_env", "鍵の入った環境変数の名前を書く", 'Specify the name of the environment variable containing the key')
    if kind == "anthropic-api" and spec.get("structured") is True:
        _error(codes.STRUCTURED_UNSUPPORTED, "structured", "anthropic-api は structured を false にするか省く", 'Omit structured or set it to false for anthropic-api')
    if kind == "openai-api" and not spec.get("base_url"):
        _error(codes.CONFIG_REQUIRED, "base_url", "openai-api の相手の base_url を書く", 'Specify the provider base_url for openai-api')


def reject_defaults(defaults):
    if defaults is not DEFAULTS_UNSET:
        _error(codes.CONFIG_LEGACY_KEY, "defaults", LEGACY_KEYS["defaults"], LEGACY_KEYS_EN["defaults"])


def validate_config(config, *, defaults=DEFAULTS_UNSET):
    """Return a detached, validated configuration; app defaults are rejected."""
    reject_defaults(defaults)
    if not isinstance(config, dict):
        _error(codes.CONFIG_INVALID, "config", "設定の最上位を辞書で指定する", 'Specify the top-level configuration as a dictionary')
    _keys(config, TOP_KEYS)
    if type(config.get("version")) is not int or config["version"] != 1:
        _error(codes.CONFIG_VERSION, "version", "version: 1 を書く", 'Set version to 1')
    if "mouths" not in config or not isinstance(config["mouths"], list):
        _error(codes.CONFIG_INVALID, "mouths", "mouths を口の並びで指定する", 'Specify mouths as a list of mouths')
    if "login_root" in config and (not isinstance(config["login_root"], str) or not config["login_root"].strip()):
        _error(codes.CONFIG_INVALID, "login_root", "login_root を空でないパスの文字列で指定する", 'Specify login_root as a nonempty path string')
    for field in ("max_commands_per_login", "max_commands_total"):
        if field in config and (type(config[field]) is not int or config[field] < 1):
            _error(codes.CONFIG_INVALID, field, f"{field} を 1 以上の整数で指定する", f"Specify {field} as a whole number of 1 or more")
    result = deepcopy(config)
    mouths, ids = [], set()
    for raw in config["mouths"]:
        _mouth(raw)
        bid = raw["id"]
        if bid in ids:
            _error(codes.CONFIG_DUPLICATE_ID, "id", "口ごとに重複しない id を書く", 'Specify a unique id for each mouth')
        ids.add(bid)
        context = ca_context(raw)
        spec = _MouthConfig(deepcopy(dict(raw)))
        spec._ca = (raw["ca_file"], context) if context is not None else None
        if spec["kind"] in ("claude", "chatgpt") and not config.get("login_root"):
            _error(codes.LOGIN_ROOT_MISSING, "login_root", "最上位に login_root を書く", 'Specify top-level login_root')
        if spec["kind"] in ("claude", "chatgpt") and not os.path.isabs(config["login_root"]):
            _error(codes.LOGIN_PATH_UNSAFE, "login_root", "login_root に絶対パスを指定する", 'Specify an absolute path for login_root')
        mouths.append(spec)
    result["mouths"] = mouths
    if any(m["kind"] in ("claude", "chatgpt") for m in mouths):
        result["login_root"] = os.path.realpath(result["login_root"])
    if "default" in config and (not isinstance(config["default"], str) or config["default"] not in ids):
        _error(codes.CONFIG_DEFAULT, "default", "設定の mouths に書いた口の id を指定する", 'Specify a mouth id from the configured mouths')
    return result


def load_config(path, *, defaults=DEFAULTS_UNSET):
    reject_defaults(defaults)
    if not path:
        return validate_config({"version": 1, "mouths": []}, defaults=defaults)
    try:
        with open(path, encoding="utf-8") as file:
            config = json.load(file)
    except (OSError, ValueError):
        raise ConfigError("設定ファイルを読めない", code=codes.CONFIG_READ_FAILED,
                          args_={"field": "LLM_CONFIG"}, fix="読める JSON の設定ファイルを指定する", fix_en='Specify a readable JSON configuration file') from None
    return validate_config(config, defaults=defaults)


def load_config_from_env(environ=None, *, defaults=DEFAULTS_UNSET):
    reject_defaults(defaults)
    environ = os.environ if environ is None else environ
    # Legacy names are errors even alongside LLM_CONFIG; their values are never read.
    names = [name for name in LEGACY_ENV if name in environ]
    if names:
        corrections = {lang: (table[names[0]] if len(names) == 1 else
                             "; ".join(name + ": " + table[name] for name in names))
                       for lang, table in (("ja", LEGACY_ENV), ("en", LEGACY_ENV_EN))}
        field = ", ".join(names)
        args = {"field": field, "replacement": corrections["ja"]}
        if len(names) > 1:
            args["names"] = names
        raise ConfigError(f"設定の {field} が不正", code=codes.CONFIG_LEGACY_ENV,
                          args_=args,
                          fix=corrections["ja"], fix_en=corrections["en"])
    if "LLM_CONFIG" in environ:
        if not environ["LLM_CONFIG"]:
            _error(codes.CONFIG_INVALID, "LLM_CONFIG", "読める JSON の設定ファイルを指定する", 'Specify a readable JSON configuration file')
        return load_config(environ["LLM_CONFIG"], defaults=defaults)
    config = {"version": 1, "mouths": []}
    fields = {"LLM_MODEL": "model", "LLM_URL": "base_url", "LLM_API_KEY_ENV": "api_key_env",
              "LLM_CA_FILE": "ca_file", "LLM_RULES_PLACEMENT": "rules_placement", "LLM_TIMEOUT": "timeout", "LLM_CLI_PATH": "executable", "LLM_IMAGES": "images"}
    if "LLM_LOGIN_ROOT" in environ:
        config["login_root"] = environ["LLM_LOGIN_ROOT"]
    if "LLM_KIND" in environ:
        kind = environ["LLM_KIND"]
        spec = {"id": kind, "kind": kind, "enabled": True}
        for name, key in fields.items():
            if name in environ:
                value = environ[name]
                if key == "images":
                    if value not in ("true", "false"):
                        _error(codes.CONFIG_INVALID, "images", "LLM_IMAGES を true または false で指定する", 'Set LLM_IMAGES to true or false')
                    value = value == "true"
                if key == "timeout":
                    try:
                        value = float(value)
                    except (TypeError, ValueError):
                        _error(codes.CONFIG_INVALID, "timeout", "LLM_TIMEOUT を正の有限の秒数で指定する", 'Set LLM_TIMEOUT to a positive finite number of seconds')
                spec[key] = value
        config["mouths"].append(spec)
        config["default"] = spec["id"]
    elif any(name in environ for name in fields):
        _error(codes.CONFIG_REQUIRED, "LLM_KIND", "LLM_KIND に口の種類を書く", 'Specify the mouth kind in LLM_KIND')
    return validate_config(config, defaults=defaults)


def load_registry(path=None, *, defaults=DEFAULTS_UNSET, search_paths=(), environ=None, **kw):
    reject_defaults(defaults)
    from . import Registry
    config = (load_config(path, defaults=defaults) if path is not None
              else load_config_from_env(environ, defaults=defaults))
    return Registry(config, search_paths=search_paths, **kw)
