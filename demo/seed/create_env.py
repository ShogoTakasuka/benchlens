"""Create only new demo credentials; never print secrets."""
import os
from pathlib import Path
import re
import secrets
import sys


def main():
    raw = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", os.environ["DEMO_RAW_KEY"])
    keys = re.findall(r"(?<![A-Za-z0-9])[a-fA-F0-9]{136}(?![A-Za-z0-9])", raw)
    if len(keys) != 1:
        raise SystemExit("Unexpected tools:genkey output; expected exactly one 136-hex key (not saved).")
    values = {"DEMO_DB_NAME": "benchlens_demo", "DEMO_DB_USER": "demo",
              "DEMO_ELAB_SECRET_KEY": keys[0]}
    for key in ("DEMO_DB_ROOT_PASSWORD", "DEMO_DB_PASSWORD", "DEMO_JWT_SECRET",
                "DEMO_ELAB_PASSWORD", "DEMO_SAMPLE_PASSWORD", "DEMO_API_KEY"):
        values[key] = secrets.token_hex(32)
    # Shorter but random password keeps the visible, human-speed typing <20 s.
    values["DEMO_APP_PASSWORD"] = secrets.token_hex(8)
    with Path(sys.argv[1]).open("x", encoding="utf-8") as f:
        os.chmod(f.fileno(), 0o600)
        f.write("".join(f"{k}={v}\n" for k, v in values.items()))


if __name__ == "__main__":
    main()
