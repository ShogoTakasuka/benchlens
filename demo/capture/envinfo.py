"""Print capture-image versions; run inside the capture container."""
from importlib.metadata import version
import json
from pathlib import Path
import re
import subprocess

from playwright.sync_api import sync_playwright


def main():
    # New builds retain their own FROM line. Existing images can run this
    # bind-mounted helper too, using their unchanged capture Dockerfile.
    source = Path("/opt/demo-capture-Dockerfile")
    if not source.exists():
        source = Path(__file__).with_name("Dockerfile")
    dockerfile = source.read_text()
    base = re.search(r"^FROM\s+(\S+)", dockerfile, re.MULTILINE | re.IGNORECASE)[1]
    info = {"base_image": base, "playwright": version("playwright")}
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            info["chromium"] = browser.version
        finally:
            browser.close()
    for package in ("fonts-noto-core", "fonts-noto-cjk", "fonts-noto-color-emoji", "ffmpeg"):
        info[package] = subprocess.check_output(
            ["dpkg-query", "-W", "-f=${Version}", package], text=True).strip()
    print(json.dumps(info, ensure_ascii=False, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
