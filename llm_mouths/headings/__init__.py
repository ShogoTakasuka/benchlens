"""Headings for text assembled by the component."""
from functools import lru_cache
from importlib.resources import files
import json


@lru_cache(maxsize=2)
def _table(lang):
    return json.loads(files(__package__).joinpath({"ja": "ja.json", "en": "en.json"}[lang]).read_text(encoding="utf-8"))


def text(key, lang):
    return _table(lang)[key]
