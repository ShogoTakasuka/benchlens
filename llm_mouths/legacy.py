"""Read historical identifiers for display and old records only.

Do not use this mapping for application authorization decisions.
"""
from types import MappingProxyType

_ROWS = {
    "claude": {"kind": "claude", "label": "Claude"},
    "chatgpt": {"kind": "chatgpt", "label": "ChatGPT"},
    "chatgpt_codex": {"kind": "chatgpt", "label": "ChatGPT"},
    "codex": {"kind": "chatgpt", "label": "ChatGPT"},
    "gemini": {"kind": "gemini-api", "label": "Gemini"},
    "gemini-api": {"kind": "gemini-api", "label": "Gemini"},
    "ollama": {"kind": "ollama", "label": "Ollama"},
    "openai": {"kind": "openai-api", "label": "OpenAI 互換 API"},
    "openai-api": {"kind": "openai-api", "label": "OpenAI 互換 API"},
    "anthropic-api": {"kind": "anthropic-api", "label": "Anthropic API"},
    "agy": {"kind": None, "label": "Antigravity (廃止)", "retired": True},
    "antigravity": {"kind": None, "label": "Antigravity (廃止)", "retired": True},
    "gemini_agy": {"kind": None, "label": "Gemini / Antigravity (廃止)", "retired": True},
}
for _row in _ROWS.values():
    _ja = _row["label"]
    _en = _ja.replace("OpenAI 互換 API", "OpenAI-compatible API").replace("廃止", "retired")
    _row["label"] = {"ja": _ja, "en": _en}
TABLE = MappingProxyType({key: MappingProxyType({**value, "label": MappingProxyType(value["label"])}) for key, value in _ROWS.items()})


def resolve(old_id):
    """Return a fresh description, or None for an unknown identifier."""
    row = TABLE.get(old_id.casefold()) if isinstance(old_id, str) else None
    return {**row, "label": dict(row["label"])} if row is not None else None
