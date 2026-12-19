"""Real UI photo capture, English and Japanese."""
from photo_scenes import (
    ai_action, button, correct_ocr, open_experiment, panel, save_note, select_photos, tap
)

FEATURE = "OCR to experiment"
EXPORT_OPTIONS = {"duration_range": (5, 12)}

def run(page, lang, ctx):
    ctx.allow_wait_subtitle_overlap = True
    open_experiment(page, lang, ctx, hold_ms=0)
    select_photos(page, ctx, [ctx.note_photo("P1")], hold_ms=0)
    card = panel(page, lang, "ocr")
    tap(page, card.get_by_text(f'{ctx.note_photo("P1")}.jpg', exact=True), hold_ms=0)
    review = card.get_by_text("Review & edit, then append" if lang == "en" else "確認・編集してから追記", exact=True)
    ai_action(page, ctx, button(card, "Extract", "抽出", lang), review, hold_ms=0, settle_ms=0)
    correct_ocr(page, card, ctx)
    save_note(page, lang, ctx, button(card, "Append to note", "実験に追記", lang),
              "📝 OCR Note to Experiment", compact=True)
