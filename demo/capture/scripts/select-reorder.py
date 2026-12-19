"""Real UI photo capture, English and Japanese."""
from photo_scenes import (
    open_experiment, preview, scene, select_photos, tap
)

FEATURE = "Select and reorder"

def run(page, lang, ctx):
    open_experiment(page, lang, ctx)
    select_photos(page, ctx, [ctx.note_photo("P1"), "P3", "P4"])
    scene(page, preview(page))
    tap(page, page.get_by_title("Move later" if lang == "en" else "後へ移動", exact=True).first, hold_ms=650)
    scene(page, preview(page), ms=900)
    ctx.shot(page)
    page.wait_for_timeout(1200)
