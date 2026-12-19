"""Real UI photo capture, English and Japanese."""
from photo_scenes import (
    assert_clear_of_fixed, button, open_experiment, scene, scroll_scene, setup_lazy, tap
)

FEATURE = "Fast on image-heavy notes"
NO_STILL = True


def setup(context, lang, ctx):
    setup_lazy(context, lang, ctx)


def run(page, lang, ctx):
    open_experiment(page, lang, ctx)
    # No image is mounted/downloaded until Show Note Content is pressed.
    show = button(page, "Show Note Content", "本文を表示", lang)
    scroll_scene(page, show)
    with ctx.slow_network(page, latency=180, download=40_960):
        tap(page, show, hold_ms=650)
        note = page.locator('.note-content-body')
        note.get_by_role('heading').first.wait_for()
        scene(page, note, ms=800)
        imgs = note.locator('img')
        if imgs.count() != 15:
            raise RuntimeError("Expected 15 note images")
        for i in (0, 3, 6):
            img = imgs.nth(i)
            img.evaluate("el => el.scrollIntoView({block:'center'})")
            scroll_scene(page, note)
            page.wait_for_timeout(350)
            assert_clear_of_fixed(page)
            page.wait_for_timeout(2100)
        if note.locator('img[data-lazy-error]').count():
            raise RuntimeError("Lazy image download failed")
