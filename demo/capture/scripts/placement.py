"""Place image placeholders and show the persisted note without selecting photos."""
import re
from urllib.parse import urlparse

from helpers import scroll_scene, tap
from strings import STRINGS

FEATURE = "In-body placement"
EXPORT_OPTIONS = {"duration_range": (10, 12), "min_fps": 4}


def run(page, lang, ctx):
    en = lang == "en"
    tap(page, page.get_by_text(STRINGS[lang]["experiments"][0], exact=True))
    ctx.wait_ai_buttons(page)
    tap(page, page.get_by_role("button", name="Place Images & Text" if en else "画像・テキストを配置", exact=True))
    toggle_title = "Open / close this section (display only)" if en else "この折りたたみ部分を開閉(表示のみ)"
    accordion = page.get_by_title(toggle_title, exact=True)
    accordion.wait_for()
    panel = accordion.locator("../../..")  # preview > BodyPlacer root

    image_title = "Insert image here" if en else "ここに画像を挿入"
    # Shorter insertion holds leave time to show the persisted note at the end.
    tap(page, panel.get_by_role("button").filter(has_text="＋ " + image_title).nth(1), hold_ms=500)
    tap(page, panel.get_by_role("button", name="📝 Text" if en else "📝 テキスト", exact=True))
    text_title = "Insert text here" if en else "ここにテキストを挿入"
    tap(page, panel.locator("td").first.get_by_title(text_title, exact=True).last, hold_ms=500)
    panel.get_by_role("textbox").fill(STRINGS[lang]["memo"])
    tap(page, panel.get_by_role("button", name="Add" if en else "追加", exact=True))
    tap(page, panel.get_by_role("button", name="🖼 Image" if en else "🖼 画像", exact=True))
    tap(page, accordion)
    tap(page, accordion.locator("..").get_by_title(image_title, exact=True).first, hold_ms=500)
    save = panel.get_by_role("button", name="Save (3 to insert)" if en else "保存 (3件挿入)", exact=True)

    saved_url = None

    def experiment_response(response, method):
        return (response.request.method == method and re.fullmatch(
            r"/api/proxy/[^/]+/api/v2/experiments/[0-9]+", urlparse(response.url).path))

    def note_patch(response):
        nonlocal saved_url
        if not experiment_response(response, "PATCH"):
            return False
        saved_url = response.url
        return True

    # Arm both listeners before Save; reload may arrive immediately after PATCH.
    # Do not reuse the placement panel: loadingDetails can unmount/remount it.
    with ctx.wait_omitted(page):
        with page.expect_response(lambda r: experiment_response(r, "GET")
                                  and r.url == saved_url, timeout=30_000) as reloaded:
            with page.expect_response(note_patch, timeout=30_000) as saved:
                tap(page, save)
            if saved.value.status != 200:
                raise RuntimeError("Note PATCH did not return 200")
            saved.value.finished()
        if reloaded.value.status != 200:
            raise RuntimeError("Note reload did not return 200")
        reloaded.value.finished()
        tap(page, page.get_by_role("button", name="Show Note Content" if en else "本文を表示", exact=True))
        heading = page.get_by_role("heading", name="Note Content" if en else "本文", exact=True)
        # BodyPlacer also uses .note-content-body; scope to the read-only note card.
        note = heading.locator("..").locator(".note-content-body")
        note.wait_for(state="visible")
        marks = ["[image01]", "[image02]", STRINGS[lang]["memo"]]
        missing = note.evaluate("(note, marks) => marks.filter(s => !note.textContent.includes(s))", marks)
        if missing:
            raise RuntimeError("Saved note is missing: " + ", ".join(missing))

    # Open native note accordions through the UI, including nested accordions.
    for mark in marks:
        closed = note.locator("details:not([open])").filter(has_text=mark)
        while closed.count():
            tap(page, closed.first.locator(":scope > summary"))
    scroll_scene(page, heading, settle_ms=0)
    visible = note.evaluate(r"""(note, marks) => {
      const preview = note.parentElement;
      if (getComputedStyle(preview).overflowY !== 'auto')
        throw new Error('Note scroll container DOM changed');
      // Measure just the saved text, rather than a whole table/cell or wrapper.
      const walker = document.createTreeWalker(note, NodeFilter.SHOW_TEXT);
      const ranges = marks.map(mark => {
        walker.currentNode = note;
        let node;
        while ((node = walker.nextNode())) {
          const start = node.textContent.indexOf(mark);
          if (start < 0) continue;
          const range = document.createRange();
          range.setStart(node, start); range.setEnd(node, start + mark.length);
          return range;
        }
        throw new Error('Saved mark has no text node: ' + mark);
      });
      const box = preview.getBoundingClientRect();
      const top = Math.max(64, box.top + preview.clientTop);
      const bottom = Math.min(innerHeight, box.top + preview.clientTop + preview.clientHeight);
      const left = Math.max(0, box.left + preview.clientLeft);
      const right = Math.min(innerWidth, box.left + preview.clientLeft + preview.clientWidth);
      const fixed = [...document.querySelectorAll('.app-container > div')].filter(el =>
        getComputedStyle(el).position === 'fixed').map(el => el.getBoundingClientRect());
      const max = preview.scrollHeight - preview.clientHeight;
      const candidates = [0, max];
      for (const range of ranges) {
        const r = range.getBoundingClientRect();
        candidates.push(preview.scrollTop + r.top - top,
                        preview.scrollTop + r.bottom - bottom);
        for (const f of fixed) candidates.push(preview.scrollTop + r.top - f.bottom,
                                               preview.scrollTop + r.bottom - f.top);
      }
      let best = {count: -1, scroll: 0, labels: []};
      for (const candidate of candidates.flatMap(n => [Math.floor(n), Math.ceil(n)])) {
        preview.scrollTop = Math.max(0, Math.min(max, candidate));
        const labels = marks.filter((_, i) => {
          const rects = [...ranges[i].getClientRects()];
          return rects.length && rects.every(r => r.width > 0 && r.height > 0 &&
            r.top >= top && r.bottom <= bottom && r.left >= left && r.right <= right &&
            !fixed.some(f => r.left < f.right && r.right > f.left && r.top < f.bottom && r.bottom > f.top));
        });
        if (labels.length > best.count) best = {count: labels.length, scroll: preview.scrollTop, labels};
      }
      preview.scrollTop = best.scroll;
      if (best.count < 1) throw new Error('No saved marks visible in note content');
      return best;
    }""", marks)
    print(f"placement/{lang} PNG: {visible['count']}/3 saved marks visible: "
          + ", ".join(visible["labels"]))
    # shot() includes the tap/bar settling wait and the fixed-control assertion.
    ctx.shot(page)
    page.wait_for_timeout(2200)
