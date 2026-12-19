"""Real UI photo capture, English and Japanese."""
import json
from html.parser import HTMLParser

from elab import FE, measure_elab_scroll
from helpers import scroll_scene
from photo_scenes import (
    button, open_experiment, scene, select_photos, tap, wait_result
)

ELAB_STILL = True
FEATURE = "Image capture and upload"

def run(page, lang, ctx):
    open_experiment(page, lang, ctx, hold_ms=0)
    select_photos(page, ctx, [ctx.note_photo("P1"), "P3"])
    size = page.locator('.uploader-container input[type="number"]').first
    tap(page, size, hold_ms=250)
    # Existing numeric control, no unapproved text entered.
    for _ in range(16):
        size.press("ArrowDown")
    scene(page, size, ms=400)
    tap(page, button(page, "Upload & Insert", "アップロードして挿入", lang), hold_ms=350)
    success = page.get_by_text("Success! Images added." if lang == "en" else "成功: 画像を追加しました。", exact=True)
    wait_result(page, success)
    tap(page, button(page, "Show Note Content", "本文を表示", lang))
    note = page.locator('.note-content-body')
    note.locator('img').first.wait_for()
    note.locator('img').first.evaluate("el => el.scrollIntoView({block:'center'})")
    scene(page, note.locator('img').first, ms=350)
    page.wait_for_function("() => [...document.querySelectorAll('.note-content-body img')].some(i => i.src.startsWith('blob:') && i.complete)")
    ctx.shot(page)
    page.wait_for_timeout(1200)


def after_video(context, lang, ctx):
    # Main page has been closed: the extra page's video is never exported.
    page = context.new_page()
    page.route("**/*", lambda route: route.continue_() if
               (not route.request.is_navigation_request() or route.request.url.startswith(FE + '/'))
               else route.abort())
    response = page.context.request.get(ctx.elab_url + '/api/v2/experiments/2',
                                        headers={"Authorization": ctx.api_key})
    if not response.ok or response.json().get('title') != ctx.text['experiments'][1]:
        raise RuntimeError("Expected seeded experiment 2 after upload")

    class Images(HTMLParser):
        def __init__(self):
            super().__init__()
            self.sources = []

        def handle_starttag(self, tag, attrs):
            src = dict(attrs).get('src')
            if tag == 'img' and src:
                self.sources.append(src)

    body = Images()
    body.feed(response.json().get('body', ''))
    if len(body.sources) != 2:
        raise RuntimeError("Expected two inserted images in experiment body")
    page.goto(FE + '/experiments.php?mode=view&id=2', wait_until='domcontentloaded')
    # Exact persisted body sources exclude attachment thumbnails and UI icons.
    images = [page.locator('img[src=' + json.dumps(src) + ']') for src in body.sources]
    for image in images:
        image.wait_for(state='attached')
        if image.count() != 1:
            raise RuntimeError("Expected one rendered copy of each body image")
        image.evaluate("el => el.scrollIntoView({block:'center'})")
        image.evaluate("el => new Promise((resolve, reject) => {"
                       "if (el.complete) return el.naturalWidth ? resolve() : reject(new Error('Body image failed'));"
                       "el.addEventListener('load', resolve, {once:true});"
                       "el.addEventListener('error', () => reject(new Error('Body image failed')), {once:true});})")
    scroll_scene(page, images[0], top=72)
    page.evaluate('document.fonts.ready')
    measure_elab_scroll(page, ctx)
    ctx.shot(page, "elabftw")
    page.close()
