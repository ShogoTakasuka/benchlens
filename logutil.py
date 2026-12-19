"""Small helpers shared by the routers for writing log lines."""

import unicodedata


def log_safe(value) -> str:
    """
    Render a request-derived value for a log line.

    Every control or format character is shown escaped: C0 and C1 controls
    (\\n, \\r, \\x1b, \\x85, ...), Unicode format characters such as the
    bidi marks and the byte-order mark (\\u200e, \\ufeff), surrogates,
    private-use and unassigned code points, and the line and paragraph
    separators (\\u2028, \\u2029). A username or a note title chosen by a
    client therefore cannot start a forged log line, hide text or move the
    terminal cursor. Tabs are kept.
    """
    out = []
    for ch in str(value):
        if ch == "\t":
            out.append(ch)
            continue
        category = unicodedata.category(ch)
        if category[0] != "C" and category not in ("Zl", "Zp"):
            out.append(ch)
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\r":
            out.append("\\r")
        elif ord(ch) < 0x100:
            out.append(f"\\x{ord(ch):02x}")
        elif ord(ch) <= 0xFFFF:
            out.append(f"\\u{ord(ch):04x}")
        else:
            out.append(f"\\U{ord(ch):08x}")
    return "".join(out)
