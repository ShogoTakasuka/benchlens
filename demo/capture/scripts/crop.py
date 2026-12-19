"""Real UI photo capture, English and Japanese."""
from photo_scenes import (
    open_experiment, preview, scene, select_photos, tap
)

FEATURE = "Crop"

def run(page, lang, ctx):
    open_experiment(page, lang, ctx)
    select_photos(page, ctx, ["P3"])
    tap(page, page.get_by_title("Crop/Edit" if lang == "en" else "トリミング/編集", exact=True), hold_ms=500)
    page.get_by_alt_text("Crop preview", exact=True).wait_for()
    tap(page, page.get_by_role("button", name="Square", exact=True), hold_ms=600)
    page.wait_for_timeout(650)
    tap(page, page.get_by_role("button", name="Done", exact=True), hold_ms=500)
    page.get_by_alt_text("Crop preview", exact=True).wait_for(state="hidden")
    scene(page, preview(page), ms=1000)
    ctx.shot(page)
    page.wait_for_timeout(1000)
