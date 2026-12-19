"""Real UI photo capture, English and Japanese."""
from photo_scenes import (
    ask, button, save_note, scene, tap
)

FEATURE = "Answer language and placement"

def run(page, lang, ctx):
    card, result = ask(page, lang, ctx, output=True, compact=True)
    tap(page, card.get_by_role("radio", name="At a position I choose" if lang == "en" else "位置を指定", exact=True), hold_ms=0)
    slot = card.get_by_title("Insert result here" if lang == "en" else "ここに結果を挿入", exact=True).nth(1)
    tap(page, slot, hold_ms=0)
    # Selection closes the preview. Reopen it to show the app's selected mark.
    tap(page, button(card, "Change position…", "位置を変更…", lang))
    chosen = card.get_by_text("✓ Result will be inserted here" if lang == "en" else "✓ ここに結果を挿入します", exact=True)
    scene(page, chosen, ms=150)
    save_note(page, lang, ctx, button(card, "Save Q&A to note", "Q&Aをノートに保存", lang),
              "🤖 Ask AI about Images", compact=True)
