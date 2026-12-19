"""Insert only existing successful media, without editing documentation prose.

Run on the host after the frame gate passes: the container writes only media.
Idempotent; refuses missing/preview reports and incomplete output sets.
"""
import argparse
import html
import json
import sys
import re
from pathlib import Path

# id: document, English section, Japanese section, English alt, Japanese alt
DESTINATIONS = {
    "api-key": ("getting-started", "Get an API key in eLabFTW", "eLabFTW で API キーを取得する", "API key", "API キー"),
    "connect": ("getting-started", "Connect", "接続する", "Connect to any eLabFTW server", "サーバーに接続"),
    "experiments": ("experiments", "Filter the list", "一覧を絞り込む", "Experiment list", "実験の一覧"),
    "accounts": ("settings", "Account registration and user management", "利用者の登録と管理", "Register and wait for approval", "登録と確認待ち"),
    "manage-users": ("settings", "Account registration and user management", "利用者の登録と管理", "Approve a registration and create a user", "登録の確認と利用者の作成"),
    "choose-llm": ("settings", "Add-ons page", "アドオンのページ", "Choose an LLM", "AI に使う LLM を選ぶ"),
    "accounts-delete": ("settings", "Delete your account", "アカウントを削除する", "Delete profile and account", "プロファイルとアカウントの削除"),
    "extras-addons": ("settings", "Add-ons page", "アドオンのページ", "Addons", "アドオン"),
    "extras-theme": ("settings", "Theme: colors and fonts", "テーマ: 色とフォント", "Color theming", "色の変更"),
    "extras-lang": ("settings", "Language", "言語", "English/Japanese UI toggle", "英語・日本語の切り替え"),
    "placement": ("placement", "Insert a text note", "テキストメモを置く", "In-body placement", "本文への配置"),
}
# Optional sixth cell specifies static output stems; default is id.gif + id.png.
DESTINATIONS.update({
    "select-reorder": ("capture-upload", "Reorder and remove", "並べ替えと削除", "Select and reorder", "選択と並べ替え"),
    "take-photo": ("capture-upload", "Select or take photos", "写真を選ぶ・撮る", "Take a photo", "写真を撮る"),
    "crop": ("capture-upload", "Crop and rotate", "トリミングと回転", "Crop", "トリミング"),
    "caption": ("capture-upload", "Captions", "キャプション", "Captions", "キャプション"),
    "upload": ("capture-upload", "Upload", "アップロード", "Image capture and upload", "アップロード"),
    "lazy-load": ("capture-upload", "What appears in the experiment body", "実験の本文に表示される内容", "Fast on image-heavy notes", "画像の遅延読み込み", ("lazy-load.gif",)),
    "ask-ai": ("ai-features", "Ask AI about Images", "画像についてAIに質問", "Ask AI", "AI に質問"),
    "ocr": ("ai-features", "OCR Note to Experiment", "ノートOCRを実験に取込", "OCR to experiment", "ノート OCR"),
    "ai-output": ("ai-features", "Choose where the result is written", "結果の書き込み先を選ぶ", "AI output", "AI の出力"),
    "ai-off": ("ai-features", "When the AI features are visible", "AI 機能が表示される条件", "AI features are opt-in", "AI features are opt-in", ("ai-off-disabled.png", "ai-off-enabled.png")),
})
for ident in ("compare", "classify", "critique"):
    DESTINATIONS[ident] = ("ai-features", "Compare / Classify / Critique", "比較・分類・批評", ident.title(), {"compare": "比較", "classify": "分類", "critique": "批評"}[ident])

README_FEATURES = {
    "connect": "Connect to any eLabFTW server",
    "upload": "Image capture and upload", "compare": "Compare / Classify / Critique",
    "ask-ai": "Ask AI", "ocr": "OCR to experiment",
    "ai-off": "AI features are opt-in", "lazy-load": "Fast on image-heavy notes",
    "experiments": "Experiment list", "accounts": "Accounts",
    "extras-theme": "Extras", "placement": "In-body placement",
}


def report_entry(root, ident, lang):
    path = root / "demo/out/capture-report.json"
    rows = json.loads(path.read_text()) if path.is_file() else []
    entries = [r for r in rows if (r["id"], r["lang"]) == (ident, lang)]
    if len(entries) != 1 or entries[0].get("status") != "ok":
        raise ValueError(f"{ident}/{lang}: successful report entry is required")
    return entries[0]


def is_preview(entry):
    return entry.get("preview") is not False or any(
        photo.get("source") != "real" for photo in entry.get("photos", []))


def insert(root, ident, lang):
    from ids import AI_IDS
    entry = report_entry(root, ident, lang)
    if is_preview(entry):
        raise ValueError(f"{ident}/{lang}: preview / placeholder capture cannot be inserted")
    document, en_section, ja_section, en_alt, ja_alt, *static = DESTINATIONS[ident]
    files = static[0] if static else (f"{ident}.gif", f"{ident}.png")
    if ident == "upload":
        files = (*files, "upload-elabftw.png")
    media = root / "docs/media" / lang
    if not all((media / name).is_file() for name in files):
        raise ValueError("All output files must exist before inserting links")
    section, alt = (en_section, en_alt) if lang == "en" else (ja_section, ja_alt)
    model = entry.get("ai_model")
    if ident in AI_IDS:
        if not isinstance(model, str) or not re.fullmatch(r"[a-zA-Z0-9_.:/-]+", model):
            raise ValueError("AI capture requires a model name in the report")
        alt += f" ({model})"
    path = root / "docs" / lang / f"{document}.md"
    text = path.read_text()
    elab_alt = ("eLabFTW screen: the uploaded images in the note body" if lang == "en" else
                "eLabFTW の画面: ノートの本文に入ったアップロード画像")
    links = {name: f"![{elab_alt if name == 'upload-elabftw.png' else alt}](../media/{lang}/{name})"
             for name in files}
    # Compare belongs between the Compare and Classify text. Refresh existing
    # links in place, with the following scene as the anchor if the pair is missing.
    if ident == "compare":
        for name, link in links.copy().items():
            pattern = rf"^!\[[^\n]*\]\(\.\./media/{lang}/{re.escape(name)}\)$"
            text, count = re.subn(pattern, lambda _: link, text, flags=re.M)
            if count:
                del links[name]
    start = text.index(f"\n## {section}\n")
    if links:
        if ident != "compare":
            names = "(?:" + "|".join(re.escape(name) for name in links) + ")"
            text = re.sub(rf"^!\[[^\n]*\]\(\.\./media/{lang}/{names}\)\n?", "", text, flags=re.M)
            start = text.index(f"\n## {section}\n")
        end = text.find("\n## ", start + 1)
        end = len(text) if end < 0 else end
        if ident == "compare":
            section_text = text[start:end]
            anchor = re.search(rf"^!\[[^\n]*\]\(\.\./media/{lang}/(?:classify|critique)\.(?:gif|png)\)$",
                               section_text, re.M)
            existing = next((name for name in files if name not in links), None)
            if existing:
                marker = re.search(rf"^!\[[^\n]*\]\(\.\./media/{lang}/{re.escape(existing)}\)$",
                                   section_text, re.M)
                if marker:
                    if existing.endswith(".png"):
                        pos = start + marker.start()
                        text = text[:pos] + links.pop("compare.gif") + "\n" + text[pos:]
                    else:
                        pos = start + marker.end()
                        text = text[:pos] + "\n" + links.pop("compare.png") + text[pos:]
            elif anchor:
                end = start + anchor.start()
        if links:
            images = "".join(link + "\n" for link in links.values())
            separator = "\n" if end < len(text) and not text[end:].startswith("\n") else ""
            text = text[:end].rstrip("\n") + "\n\n" + images + separator + text[end:]
    # Prepare both documents before writing either one.
    readme = None
    if lang == "en" and ident in README_FEATURES:
        readme_path = root / "README.md"
        readme = readme_path.read_text()
        feature = README_FEATURES[ident]
        filename = files[0]
        readme_alt = feature + (f" ({model})" if ident in AI_IDS else "")
        image = f'  <img src="docs/media/en/{filename}" alt="{html.escape(readme_alt, quote=True)}" width="280">\n'
        pattern = rf'^[^\S\n]*<img src="docs/media/en/{re.escape(filename)}"[^\n]*>\n?'
        readme = re.sub(pattern, "", readme, flags=re.M)
        start = readme.index(f"- **{feature}**")
        ends = [pos for marker in ("\n- ", "\n## ")
                if (pos := readme.find(marker, start + 1)) >= 0]
        end = min(ends, default=len(readme))
        readme = readme[:end].rstrip("\n") + "\n\n" + image + readme[end:]
    # Moving an image must not leave an extra blank line behind.
    path.write_text(re.sub(r"\n{3,}", "\n\n", text))
    if readme is not None:
        readme_path.write_text(readme)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--id", choices=DESTINATIONS)
    parser.add_argument("--lang", choices=("en", "ja"))
    parser.add_argument("--check-preview", action="store_true",
                        help="exit 0 for preview, 3 for public, 1 for invalid report")
    parser.add_argument("--public-matrix", type=Path)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[2]
    try:
        if args.public_matrix:
            pairs = [line.split() for line in args.public_matrix.read_text().splitlines()]
            public = [(i, lang) for i, lang in pairs if not is_preview(report_entry(root, i, lang))]
            args.public_matrix.write_text("".join(f"{i} {lang}\n" for i, lang in public))
            return 0
        if not args.id or not args.lang:
            parser.error("--id and --lang are required")
        if args.check_preview:
            return 0 if is_preview(report_entry(root, args.id, args.lang)) else 3
        insert(root, args.id, args.lang)
        return 0
    except (ValueError, OSError, KeyError) as error:
        print(f"Refused: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
