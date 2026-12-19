"""Optional example messages. Applications may supply their own translations."""
from functools import lru_cache
from importlib.resources import files
import json
import re

from .. import codes


@lru_cache(maxsize=2)
def _table(lang):
    return json.loads(files(__package__).joinpath({"ja": "ja.json", "en": "en.json"}[lang]).read_text(encoding="utf-8"))


@lru_cache(maxsize=2)
def _user_table(lang):
    return json.loads(files(__package__).joinpath(
        {"ja": "ja_user.json", "en": "en_user.json"}[lang]).read_text(encoding="utf-8"))


def text(code, args=None, lang="ja", *, audience="admin"):
    """Format safe named arguments; retain missing placeholders verbatim.

    The supplied tables cover Japanese and English and the identifiers in codes.
    audience="user" selects user wording where supplied, otherwise admin wording.
    No attribute lookup or format specification is evaluated in arguments.
    """
    table = _table(lang)
    key = code
    if key not in table:
        key = next((family for family in codes.FAMILIES if code.startswith(family)), code)
    template = _user_table(lang).get(key, table[key]) if audience == "user" else table[key]
    args = args or {}
    return re.sub(r"\{([a-z_]+)\}",
                  lambda match: str(args[match[1]]) if match[1] in args else match[0], template)


def for_error(exc, lang="ja", *, audience="admin"):
    """Format an error with its English correction when explicitly available."""
    args = exc.args_
    fix_en = getattr(exc, "fix_en", None)
    if lang == "en" and fix_en is not None:
        args = {**args, "replacement": fix_en}
    return text(exc.code, args, lang, audience=audience)
