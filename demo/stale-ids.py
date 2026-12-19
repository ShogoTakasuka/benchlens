"""Suggest IDs to recapture by comparing MEDIA.md app trees with HEAD."""
from pathlib import Path
import re
import shlex
import sys
import subprocess

from app_tree import ROOT, app_tree, git

# Screens visible during each current script, including initial/navigation screens.
# Nested panels rendered by Uploader are included conservatively for placement.
SCREENS = {
    "api-key": set(),  # Only eLabFTW UI; enabled app is probed outside video.
    "accounts": {"Auth", "LanguageToggle"},
    "manage-users": {"Auth", "ManageUsers", "LanguageToggle"},
    "choose-llm": {"Dashboard", "AddonsPage", "LLMPicker", "ThemeAddon", "LanguageToggle"},
    "accounts-delete": {"Auth", "LanguageToggle"},
    "connect": {"Auth", "Dashboard", "LanguageToggle"},
    "experiments": {"Dashboard", "LanguageToggle"},
    "extras-addons": {"Dashboard", "AddonsPage", "LLMPicker", "ThemeAddon", "LanguageToggle"},
    "extras-theme": {"Dashboard", "AddonsPage", "LLMPicker", "ThemeAddon", "LanguageToggle"},
    "extras-lang": {"Dashboard", "LanguageToggle"},
    "placement": {"Dashboard", "Uploader", "BodyPlacer", "ImageCropper", "ImageCompare",
                  "ImageQA", "ImageOCR", "LLMOptions", "LazyThumb", "LanguageToggle"},
}


def affected(path, ident):
    prefix = "frontend/src/components/"
    # Unknown/new scripts and nested/unknown components fall back to all IDs.
    known = set().union(*SCREENS.values())
    component = Path(path).stem
    if (not path.startswith(prefix) or "/" in path[len(prefix):]
            or component not in known or ident not in SCREENS):
        return True
    return component in SCREENS[ident]


def main():
    current = app_tree()
    stale = set()
    cache = {}
    lines = (ROOT / "docs/media/MEDIA.md").read_text().splitlines()
    all_ids = {p.stem for p in (ROOT / "demo/capture/scripts").glob("*.py")
               if re.fullmatch(r"[a-z][a-z0-9-]*", p.stem)}
    recorded = set()
    for line in lines:
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        if not line.startswith("|") or len(cells) != 9 or cells[1] not in ("en", "ja"):
            continue
        ident, lang = cells[:2]
        if ident in all_ids:
            recorded.add((ident, lang))
        elif ident == "upload-elabftw":
            # The upload take also writes the separate eLabFTW still.
            ident = "upload"
        else:
            continue
        match = re.search(r"\btree ([0-9a-f]{12,40})\b", cells[6])
        old = match[1] if match else None
        if old and current.startswith(old):
            continue
        if old not in cache:
            # Explicitly resolve to a tree: missing and ambiguous abbreviations fail closed.
            try:
                result = (git("rev-parse", "--verify", old + "^{tree}",
                              stderr=subprocess.DEVNULL).decode().strip() if old else None)
            except subprocess.CalledProcessError:
                result = None
            cache[old] = (git("diff", "--no-renames", "--name-only", "-z", result, current).decode().strip("\0").split("\0")
                          if result else None)
        paths = cache[old]
        if paths is None:
            print(f"{ident}/{lang}: 旧 tree {old or '(記録なし)'} を参照できないため、全 id を対象にします。")
            stale.update(all_ids)
        else:
            paths = [p for p in paths if p]
            print(f"{ident}/{lang}: tree {old} → {current[:12]}")
            for path in paths:
                print(f"  {path}")
            if any(affected(path, ident) for path in paths):
                stale.add(ident)
    for ident in sorted(all_ids):
        missing = [lang for lang in ("en", "ja") if (ident, lang) not in recorded]
        if missing:
            print(f"{ident}: 撮影記録なし ({', '.join(missing)})")
            stale.add(ident)
    if stale:
        print("画面が変わった可能性がある id: " + ",".join(sorted(stale)))
        print("./demo/make-media.sh --ids " + shlex.quote(",".join(sorted(stale))))
    else:
        print("撮り直し不要")
    return 0


if __name__ == "__main__":
    sys.exit(main())
