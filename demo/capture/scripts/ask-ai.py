"""Real UI photo capture, English and Japanese."""
from photo_scenes import (
    ask, button, save_note, scene
)

FEATURE = "Ask AI"

def run(page, lang, ctx):
    card, result = ask(page, lang, ctx)
    scene(page, result, ms=800)
    save_note(page, lang, ctx, button(card, "Save Q&A to note", "Q&Aをノートに保存", lang),
              "🤖 Ask AI about Images")
