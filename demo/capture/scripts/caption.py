"""Real UI photo capture, English and Japanese."""
from photo_scenes import (
    ai_action, button, open_experiment, preview, scene, select_photos, tap, wait_result
)

FEATURE = "Captions"

def run(page, lang, ctx):
    open_experiment(page, lang, ctx)
    select_photos(page, ctx, ["P3"])
    area = preview(page).locator("textarea")
    ctx.type(page, area, "caption")
    scene(page, preview(page), ms=700)
    short = page.get_by_title("AI: short comment (1-2 sentences)" if lang == "en" else "AI: 短いコメント（1〜2文）", exact=True)
    ai_action(page, ctx, short, short.and_(page.locator(":enabled")))
    page.wait_for_function("""original =>
        document.querySelector('.uploader-container textarea')?.value.trim() &&
        document.querySelector('.uploader-container textarea').value !== original""",
        arg=ctx.text["caption"])
    # Delete one existing sentence by selection and Backspace. No prose typed.
    span = area.evaluate("""el => {
      const parts = [...new Intl.Segmenter(document.documentElement.lang || undefined,
        {granularity:'sentence'}).segment(el.value)];
      if (parts.length < 2) return null;
      const last = parts[parts.length - 1];
      return [last.index, el.value.length];
    }""")
    if span is None:
        raise RuntimeError("Short draft has only one sentence; cannot leave an edited caption by deleting one")
    tap(page, area, hold_ms=500)
    area.evaluate('(el, span) => el.setSelectionRange(...span)', span)
    area.press("Backspace")
    caption = area.input_value().strip()
    if not caption:
        raise RuntimeError("Edited caption is empty")
    scene(page, preview(page), ms=500)
    tap(page, button(page, "Upload & Insert", "アップロードして挿入", lang))
    success = page.get_by_text("Success! Images added." if lang == "en" else
                               "成功: 画像を追加しました。", exact=True)
    wait_result(page, success)
    tap(page, button(page, "Show Note Content", "本文を表示", lang))
    marked_caption = page.locator(".note-content-body").get_by_text(
        f"{caption} {ctx.ai_mark}", exact=True)
    marked_caption.wait_for()
    # The photo loads only once it is scrolled into view and then pushes the
    # caption down, so scroll to the caption again after it has loaded.
    note = page.locator(".note-content-body")
    photo = note.locator("img").last
    photo.evaluate("el => el.scrollIntoView({block:'center'})")
    page.wait_for_function(
        "el => el.src.startsWith('blob:') && el.complete", arg=photo.element_handle())
    marked_caption.evaluate("el => el.scrollIntoView({block:'end'})")
    # The parent is the element that scrolls inside the page.
    scene(page, note.locator(".."), ms=900)
    if not marked_caption.evaluate("""el => {
        const box = el.getBoundingClientRect();
        const view = el.closest('.note-content-body').parentElement.getBoundingClientRect();
        return box.top >= Math.max(0, view.top) &&
            box.bottom <= Math.min(innerHeight, view.bottom) + 1;
    }"""):
        raise RuntimeError("The caption with its AI mark is outside the visible note")
    ctx.shot(page)
    page.wait_for_timeout(1000)
