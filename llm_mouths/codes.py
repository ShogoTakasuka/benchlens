"""Stable error identifiers and their display argument names.

Meanings must not change without a version change. Additions must also update the
fixed inventory in tests/test_shape_messages_records.py and both message tables.
ARGS names describe safe display values, never raw input or diagnostic details.
HTTP and finish identifiers use one table entry per family.
"""
LOGIN_EXPIRED = "login_expired"
NO_LOGIN_FOR_USER = "no_login_for_user"
QUOTA_EXCEEDED = "quota_exceeded"
TIMEOUT = "timeout"
TOOL_ATTEMPTED = "tool_attempted"
BLOCKED = "blocked"
IMAGES_UNSUPPORTED = "images_unsupported"
CONFIG_UNKNOWN_KEY = "config_unknown_key"
RETIRED_KIND = "retired_kind"
API_KEY_REJECTED = "api_key_rejected"
STRUCTURED_UNSUPPORTED = "structured_unsupported"
KEY_ENV_MISSING = "key_env_missing"
BACKEND_UNAVAILABLE = "backend_unavailable"
USER_CONFIG_LOADED = "user_config_loaded"
SPAWN_FAILED = "spawn_failed"
BAD_RESPONSE = "bad_response"
BACKEND_ERROR = "backend_error"
CONTEXT_TOO_LARGE = "context_too_large"
NO_MODEL = "no_model"
MODEL_NOT_ALLOWED = "model_not_allowed"
MODEL_NOT_LISTED = "model_not_listed"
REPORTED_VALUE_DROPPED = "reported_value_dropped"
NO_KEY = "no_key"
UNREACHABLE = "unreachable"
READ_FAILED = "read_failed"
FAKE_ERROR = "fake_error"
RESPONSE_TOO_LARGE = "response_too_large"
TRUNCATED = "truncated"
INVALID_TIMEOUT = "invalid_timeout"
INVALID_TEMPERATURE = "invalid_temperature"
RULES_NOT_DELIVERED = "rules_not_delivered"
LANG_MISSING = "lang_missing"
INPUT_TOO_LARGE = "input_too_large"
BAD_JSON = "bad_json"
IMAGES_TOO_MANY = "images_too_many"
IMAGE_TOO_LARGE = "image_too_large"
IMAGE_TYPE_UNSUPPORTED = "image_type_unsupported"
AI_OFF = "ai_off"
CONFIG_INVALID = "config_invalid"
CONFIG_LEGACY_KEY = "config_legacy_key"
CONFIG_LEGACY_ENV = "config_legacy_env"
CONFIG_UNKNOWN_KIND = "config_unknown_kind"
CONFIG_LEGACY_KIND = "config_legacy_kind"
CONFIG_VERSION = "config_version"
CONFIG_REQUIRED = "config_required"
CONFIG_DUPLICATE_ID = "config_duplicate_id"
CONFIG_DEFAULT = "config_default"
CONFIG_DEFAULT_OVERRIDE = "config_default_override"
LOGIN_ROOT_MISSING = "login_root_missing"
KIND_UNIMPLEMENTED = "kind_unimplemented"
CONFIG_READ_FAILED = "config_read_failed"
INVALID_USER_ID = "invalid_user_id"
LOGIN_PATH_UNSAFE = "login_path_unsafe"
LOGIN_STATE_UNKNOWN = "login_state_unknown"
LOGIN_NOT_APPLICABLE = "login_not_applicable"
MOUTH_NOT_FOUND = "mouth_not_found"
NOT_CONFIRMED = "not_confirmed"
LOGIN_FAILED = "login_failed"
LOGOUT_FAILED = "logout_failed"
LOGOUT_TIMEOUT = "logout_timeout"
LOGIN_IN_PROGRESS = "login_in_progress"
LOGIN_TIMEOUT = "login_timeout"
LOGIN_URL_NOT_FOUND = "login_url_not_found"
LOGIN_USER_MISMATCH = "login_user_mismatch"
LOGIN_NOT_SUPPORTED = "login_not_supported"
LOGIN_HANDLE_CLOSED = "login_handle_closed"
LOGIN_CODE_INVALID = "login_code_invalid"
LOGIN_BUSY = "login_busy"
COMMANDS_BUSY = "commands_busy"
LOGIN_DETACHING = "login_detaching"
ACCOUNT_DELETING = "account_deleting"
RETIREMENT_MISMATCH = "retirement_mismatch"
BLOCKING_IN_EVENT_LOOP = "blocking_in_event_loop"
HTTP_PREFIX = "http_"
FINISH_PREFIX = "finish_"

FAMILIES = (HTTP_PREFIX, FINISH_PREFIX)

ALL = frozenset(value for name, value in tuple(globals().items())
                if name.isupper() and isinstance(value, str) and not name.endswith("_PREFIX"))


def http_error(status):
    """Existing HTTP status code family."""
    return HTTP_PREFIX + str(status)


def finish_error(reason):
    """Existing provider finish-reason family."""
    # Never turn arbitrary provider output into a recorded identifier.
    known = {"SAFETY", "RECITATION", "OTHER", "BLOCKLIST", "PROHIBITED_CONTENT",
             "SPII", "MALFORMED_FUNCTION_CALL", "UNEXPECTED_TOOL_CALL",
             "IMAGE_SAFETY", "IMAGE_PROHIBITED_CONTENT", "IMAGE_OTHER",
             "NO_IMAGE", "FINISH_REASON_UNSPECIFIED"}
    return FINISH_PREFIX + reason.lower() if isinstance(reason, str) and reason in known else BACKEND_ERROR


ARGS = {code: () for code in ALL | set(FAMILIES)}
for _code in (CONFIG_INVALID, CONFIG_UNKNOWN_KEY, CONFIG_LEGACY_KEY,
              CONFIG_LEGACY_ENV, CONFIG_UNKNOWN_KIND, CONFIG_LEGACY_KIND,
              CONFIG_VERSION, CONFIG_REQUIRED, CONFIG_DUPLICATE_ID,
              CONFIG_DEFAULT, CONFIG_DEFAULT_OVERRIDE, LOGIN_ROOT_MISSING,
              RETIRED_KIND, STRUCTURED_UNSUPPORTED, LOGIN_PATH_UNSAFE):
    ARGS[_code] = ("field", "replacement")
ARGS[CONFIG_READ_FAILED] = ("field",)
ARGS[KIND_UNIMPLEMENTED] = ("kind",)
ARGS[BLOCKED] = ("reason",)
ARGS[IMAGES_TOO_MANY] = ("count", "limit")
ARGS[IMAGE_TOO_LARGE] = ("bytes", "limit")

ARGS[RESPONSE_TOO_LARGE] = ("limit",)

ARGS[MODEL_NOT_LISTED] = ("field", "model")
ARGS[REPORTED_VALUE_DROPPED] = ("field",)

ARGS[INPUT_TOO_LARGE] = ("limit",)

# Mouth-specific configuration failures may identify the configured mouth.
ARGS[CONFIG_INVALID] = ("field", "replacement", "mouth_id")

ARGS[CONFIG_LEGACY_ENV] += ("names",)
