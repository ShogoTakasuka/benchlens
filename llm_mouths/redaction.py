"""Remove known credentials before diagnostic text is shortened or recorded."""
import json
import os
import re
from urllib.parse import quote, quote_plus, urlsplit, unquote, unquote_plus


_SCHEME_CHARS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789+.-")
_LETTERS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ")
# Characters that end the user-information part of a URL (whitespace, "/", "?" and "#").
_USERINFO_END = frozenset("/?#")
_MIN_SEGMENT = 8
_PERCENT = re.compile(r"%[0-9A-F]{2}")
_PROXY_SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:/{1,2}")


def _url_credentials(text):
    """Replace "user:password@" after "scheme://" with "***@" in time linear in len(text).

    Each "://" is looked at once: the scheme is read backwards up to the previous character that cannot be
    part of one, and the user information forwards up to the next separator, so no stretch of text is
    scanned more than a constant number of times. (A regular expression with an unbounded scheme part
    took quadratic time on text such as "a.a.a.a...".)
    """
    if "://" not in text:
        return text
    out, kept, i, size = [], 0, 0, len(text)
    while True:
        j = text.find("://", i)
        if j < 0:
            break
        i = j + 3
        start = j
        while start > kept and text[start - 1] in _SCHEME_CHARS:
            start -= 1
        while start < j and text[start] not in _LETTERS:
            start += 1
        if start == j:
            continue
        end = i
        while end < size and text[end] not in _USERINFO_END and not text[end].isspace():
            end += 1
        at = text.rfind("@", i, end)
        if at < 0:
            continue
        out.append(text[kept:i])
        out.append("***@")
        kept = i = at + 1
    out.append(text[kept:])
    return "".join(out)


_JSON_ESCAPE = re.compile(r"\\u([0-9a-fA-F]{4})|\\/")


def _json_unescape(text):
    return _JSON_ESCAPE.sub(lambda match: chr(int(match.group(1), 16)) if match.group(1) else "/", text)


def _lower_percent(text):
    return _PERCENT.sub(lambda match: match.group().lower(), text)


def _unicode_escapes(value, upper):
    """"\\uXXXX" for every character that is not an ASCII letter or digit (a JSON writer may escape any of them)."""
    if any(ord(c) > 0xFFFF for c in value):
        return ""
    template = "\\u%04X" if upper else "\\u%04x"
    return "".join(c if c.isascii() and c.isalnum() else template % ord(c) for c in value)


def _forms(value):
    """The ways a secret can appear in diagnostic text: as is, escaped, encoded or with its blanks removed."""
    forms = {value, quote(value, safe=""), quote_plus(value), _lower_percent(quote(value, safe="")),
             _lower_percent(quote_plus(value)),
             repr(value)[1:-1], json.dumps(value)[1:-1], value.encode("unicode_escape").decode("ascii"),
             json.dumps(value)[1:-1].replace("/", "\\/"), value.replace("/", "\\/"),
             _unicode_escapes(value, True), _unicode_escapes(value, False)}
    forms.discard("")
    stripped = value.strip()
    if len(stripped) >= _MIN_SEGMENT and stripped != value:
        forms.update((stripped, quote(stripped, safe=""), quote_plus(stripped), repr(stripped)[1:-1]))
    # A value with whitespace or control characters inside is also removed piece by piece.
    pieces = [piece for piece in "".join(c if c.isprintable() and not c.isspace() else "\n" for c in value).split("\n")
              if len(piece) >= _MIN_SEGMENT]
    if len(pieces) > 1 or (pieces and pieces[0] != stripped):
        forms.update(pieces)
    return forms


def _userinfo_secrets(value):
    """The credentials in a proxy or URL value read the way urllib reads it: the part before the last "@", with or
    without a scheme, and without stopping at "/", "?" or "#" (urlsplit does stop there, and then finds nothing)."""
    if not isinstance(value, str) or "@" not in value:
        return []
    userinfo = _PROXY_SCHEME.sub("", value.strip().rsplit("@", 1)[0])
    found = [userinfo] if userinfo else []
    user, separator, password = userinfo.partition(":")
    found.extend(part for part in (user, password) if part and separator)
    found.extend(unquote(part) for part in list(found) if unquote(part) != part)
    return found


_DECODERS = (_json_unescape, unquote, unquote_plus)
_DECODE_DEPTH = 3
_DECODE_ROUNDS = 4


def _remove_decoded(text, removed):
    """A secret written with a mix of escapes ("\\/" for one character, "\\u002b" for another, "%2f" next to a plain
    one, or one encoding inside another) matches no single form. The text is decoded in every order of the decoders
    up to _DECODE_DEPTH layers; where a secret appears the decoded text, with it removed, is used. This is repeated
    (up to _DECODE_ROUNDS times) for text that holds the secret in more than one writing."""
    for _ in range(_DECODE_ROUNDS):
        found = None
        frontier, seen = [text], {text}
        for _depth in range(_DECODE_DEPTH):
            following = []
            for candidate in frontier:
                for decode in _DECODERS:
                    decoded = decode(candidate)
                    if decoded in seen:
                        continue
                    seen.add(decoded)
                    cleaned = removed(decoded)
                    if cleaned != decoded:
                        found = cleaned
                        break
                    following.append(decoded)
                if found is not None:
                    break
            if found is not None:
                break
            frontier = following
        if found is None:
            return text
        text = found
    return text


def scrub(text, *, secrets=(), environ=None):
    text = str(text)
    env = os.environ if environ is None else environ
    values = list(secrets)
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        try:
            proxy = urlsplit(env.get(name, ""))
            values.extend(unquote(value) for value in (proxy.username, proxy.password) if value)
        except ValueError:
            pass
        values.extend(_userinfo_secrets(env.get(name, "")))
    variants = {variant for value in values if isinstance(value, str) and value for variant in _forms(value)}
    ordered = sorted(variants, key=len, reverse=True)

    def removed(candidate):
        for value in ordered:
            candidate = candidate.replace(value, "***")
        return candidate

    cleaned = removed(text)
    if ordered:
        cleaned = _remove_decoded(cleaned, removed)
    return _url_credentials(cleaned)


def scrub_record(value, *, secrets=()):
    if isinstance(value, str):
        return scrub(value, secrets=secrets)
    if isinstance(value, dict):
        return {scrub_record(k, secrets=secrets): scrub_record(v, secrets=secrets) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [scrub_record(v, secrets=secrets) for v in value]
    return value
