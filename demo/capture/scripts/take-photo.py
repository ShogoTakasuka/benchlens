"""Real UI photo capture, English and Japanese."""
from photo_scenes import (
    open_experiment, preview, scene, select_photos
)

FEATURE = "Take a photo"

def run(page, lang, ctx):
    open_experiment(page, lang, ctx)
    select_photos(page, ctx, ["P3"], camera=True)
    scene(page, preview(page), ms=1600)
    ctx.shot(page)
    page.wait_for_timeout(1800)
