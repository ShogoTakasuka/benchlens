"""log_safe: request-derived values cannot forge or mangle log lines."""

import pytest

from logutil import log_safe


def test_line_breaks_and_controls_are_escaped():
    forged = "bob\n2026-10-20 10:00:00,000 - auth_router - INFO - User logged in: admin"
    rendered = log_safe(forged)
    assert "\n" not in rendered and "\r" not in rendered
    assert rendered.startswith("bob\\n2026-10-20")
    assert log_safe("a\rb") == "a\\rb"
    assert log_safe("esc\x1b[2Jape") == "esc\\x1b[2Jape"
    assert log_safe("del\x7f") == "del\\x7f"


@pytest.mark.parametrize("raw, shown", [
    ("nel\x85x", "nel\\x85x"),              # C1 control (next line)
    ("ls x", "ls\\u2028x"),            # line separator
    ("ps x", "ps\\u2029x"),            # paragraph separator
    ("bidi‎x", "bidi\\u200ex"),        # left-to-right mark (format character)
    ("rlo‮x", "rlo\\u202ex"),          # right-to-left override
    ("bom﻿x", "bom\\ufeffx"),          # zero-width no-break space
    ("puax", "pua\\ue000x"),          # private use
    ("astral\U000e0001x", "astral\\U000e0001x"),  # language tag (format, beyond the BMP)
])
def test_unicode_control_and_format_characters_are_escaped(raw, shown):
    assert log_safe(raw) == shown


def test_ordinary_text_is_unchanged():
    assert log_safe("Lab A / 実験ノート (2026) <b>") == "Lab A / 実験ノート (2026) <b>"
    assert log_safe("tab\tkept") == "tab\tkept"
    assert log_safe("émoji 🧪 and ß") == "émoji 🧪 and ß"
    assert log_safe(42) == "42"
