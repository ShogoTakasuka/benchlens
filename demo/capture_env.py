"""Compare capture versions and publish the baseline only after success (stdlib)."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import subprocess

FIELDS = ("base_image", "playwright", "chromium", "fonts-noto-core", "fonts-noto-cjk",
          "fonts-noto-color-emoji", "ffmpeg", "elabftw")
START = "<!-- capture-environment -->"
END = "<!-- /capture-environment -->"


def read_current(path):
    info = json.loads(path.read_text())
    # Older envinfo/baselines have no eLabFTW observation. Never infer one.
    info.setdefault("elabftw", "不明")
    if set(info) != set(FIELDS) or any(not isinstance(v, str) or not v for v in info.values()):
        raise ValueError("envinfo の項目または値が不正です")
    return info


def elab_version(container):
    """Read the demo container's actual creation image tag, never a compose default."""
    if not container or not re.fullmatch(r"[0-9a-f]{12,64}", container):
        return "不明"
    try:
        # Check the demo project/service in the same limited inspection.
        output = subprocess.check_output([
            "docker", "inspect", "--format",
            '{{.Config.Image}}\n{{index .Config.Labels "com.docker.compose.project"}}\n'
            '{{index .Config.Labels "com.docker.compose.service"}}', container],
            text=True, stderr=subprocess.DEVNULL, timeout=10).strip().splitlines()
    except (OSError, subprocess.SubprocessError):
        return "不明"
    if len(output) != 3 or output[1:] != ["benchlens-demo", "elabftw-demo"]:
        return "不明"
    match = re.fullmatch(r"(?:docker.io/)?elabftw/elabimg:(\d+\.\d+\.\d+(?:[-+][\w.-]+)?)", output[0])
    return match[1] if match else "不明"


def differences(old, current):
    return [key for key in sorted((set(old) | set(current)) - {"changed_at"})
            if old.get(key) != current.get(key)]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("compare", "publish"))
    parser.add_argument("current", type=Path)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("--allow-env-change", action="store_true")
    parser.add_argument("--matrix", type=Path)
    parser.add_argument("--elab-container", help="demo container ID from compose ps -q elabftw-demo")
    args = parser.parse_args()
    current = read_current(args.current)
    if args.elab_container is not None:
        if args.action != "compare":
            parser.error("--elab-container is only supported by compare")
        current["elabftw"] = elab_version(args.elab_container)
    if args.action == "compare":
        # Keep the observation in the private current file for each take and publish.
        args.current.write_text(json.dumps(current, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
    old = json.loads(args.baseline.read_text()) if args.baseline.exists() else None
    changed = differences(old, current) if old is not None else list(FIELDS)
    if args.action == "compare":
        if old is None:
            print("撮影環境の基準ファイルがありません。初回として、全撮影成功後に記録します。")
        elif changed:
            for key in changed:
                print(f"{key}: {old.get(key, '(なし)')} → {current.get(key, '(なし)')}")
            if not args.allow_env_change:
                print("撮影環境が異なります。確認後 --allow-env-change で撮影してください。")
                return 1
        else:
            print("撮影環境は基準と一致しています。")
        return 0

    if old is not None and changed and not args.allow_env_change:
        raise ValueError("環境の更新には --allow-env-change が必要です")
    if args.matrix is None:
        parser.error("publish requires --matrix")
    media = args.baseline.parent / "MEDIA.md"
    text = media.read_text()
    rows = set()
    for line in text.splitlines():
        cells = [c.strip() for c in line.strip("|").split("|")]
        if len(cells) == 9 and cells[1] in ("en", "ja"):
            rows.add((cells[0], cells[1]))
    selected = {tuple(line.split()) for line in args.matrix.read_text().splitlines()}
    partial = bool(rows - selected)
    previous_note = ""
    if START in text:
        before, rest = text.split(START, 1)
        block, after = rest.split(END, 1)
        previous_note = "\n".join(line for line in block.splitlines() if line.startswith("> "))
        text = before.rstrip() + after
    stamp = (datetime.now(timezone.utc).isoformat(timespec="seconds") if changed
             else (old or {}).get("changed_at"))
    if stamp is not None:
        current["changed_at"] = stamp
    note = previous_note if partial else ""
    if changed and partial:
        message = f"> 撮影環境が変わりました（changed_at: {stamp}）。今回の対象外の id・言語は古い環境のままです。"
        note = "\n".join(filter(None, (note, message)))
    lines = [START, "", "撮影環境の記録: [capture-env.json](capture-env.json)。", "",
             "| 項目 | 版 |", "| --- | --- |"]
    lines.extend(f"| {key} | {current[key]} |" for key in FIELDS)
    lines.append(f"| changed_at | {current.get('changed_at', '未記録（envinfo の直接出力）')} |")
    if note:
        lines.extend(("", note))
    lines.extend(("", END))
    # Only called after every selected capture and the container-safety check succeed.
    media.write_text(text.rstrip() + "\n\n" + "\n".join(lines) + "\n")
    args.baseline.write_text(json.dumps(current, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
