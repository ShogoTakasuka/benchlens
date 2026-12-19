"""Photo-script UI actions. No mock responses or application content injection."""
import re
from difflib import SequenceMatcher
from html import escape
from urllib.parse import urlparse

from helpers import DemoApiError, assert_clear_of_fixed, scroll_scene, tap
from strings import STRINGS


def button(page, en, ja, lang):
    return page.get_by_role("button", name=en if lang == "en" else ja, exact=True)


def scene(page, target, *, ms=650):
    scroll_scene(page, target, settle_ms=0)
    page.wait_for_timeout(350)
    assert_clear_of_fixed(page)
    page.wait_for_timeout(ms)


def open_experiment(page, lang, ctx, *, hold_ms=400):
    title = page.get_by_text(STRINGS[lang]["experiments"][1], exact=True)
    tap(page, title, hold_ms=hold_ms)
    page.locator(".uploader-container").wait_for()
    ctx.wait_ai_buttons(page)


def select_photos(page, ctx, names, *, camera=False, hold_ms=500):
    paths = [str(ctx.photo(ctx.note_photo(n))) for n in names]
    selector = 'label[for="cameraInput"]' if camera else 'label[for="fileInput"]'
    if camera and page.locator('#cameraInput').get_attribute('capture') != 'environment':
        raise RuntimeError("Camera input changed")
    with page.expect_file_chooser() as chooser:
        tap(page, page.locator(selector), hold_ms=hold_ms)
    chooser.value.set_files(paths)
    page.get_by_alt_text("Preview 0", exact=True).wait_for()


def preview(page):
    return page.get_by_alt_text("Preview 0", exact=True).locator("../..")


def panel(page, lang, kind):
    labels = {"qa": ("Ask AI about Images", "画像についてAIに質問"),
              "ocr": ("OCR Note to Experiment", "ノートOCRを実験に取込"),
              "compare": ("Compare / Classify / Critique", "比較・分類・批評")}
    control = button(page, *labels[kind], lang)
    tap(page, control)
    # Uploader renders each open addon inside a card with an h4 heading.
    return page.get_by_role("heading", name=labels[kind][0 if lang == "en" else 1], exact=True).locator("..")


def check_error(page):
    error = page.get_by_text(re.compile(r"^(Error:|エラー:|Load Error|読み込みエラー)"))
    if error.count() and error.first.is_visible():
        raise RuntimeError("Application displayed an error")


def wait_result(page, result):
    error = page.get_by_text(re.compile(r"^(Error:|エラー:)"))
    result.or_(error).first.wait_for(state="visible", timeout=200_000)
    check_error(page)


def ai_action(page, ctx, control, result, *, hold_ms=400, settle_ms=300):
    ctx.use_ai()
    scroll_scene(page, control, settle_ms=settle_ms)
    # Also detect caption failures which Uploader currently swallows in catch().
    with ctx.wait_omitted(page):
        with page.expect_response(lambda r: urlparse(r.url).path in
                                  ("/api/llm/ask", "/api/llm/extract"), timeout=200_000) as response:
            tap(page, control, hold_ms=hold_ms)
        if not response.value.ok:
            raise RuntimeError("AI response failed")
        response.value.finished()
        payload = response.value.json()
        if (payload.get("mouth_id") != "ollama" or payload.get("label") != "Ollama"
                or payload.get("model") != ctx.expected_model or payload.get("model_source") == "unknown"):
            raise DemoApiError("AI response did not identify the configured demo Ollama and model.")
        if urlparse(response.value.url).path.endswith('/ask') and not payload.get('answer', '').strip():
            raise RuntimeError("AI returned an empty answer")
        if urlparse(response.value.url).path.endswith('/extract') and not any(payload.get('data', {}).values()):
            raise RuntimeError("OCR returned an empty preview")
        wait_result(page, result)


def save_note(page, lang, ctx, control, provenance, *, compact=False):
    """Wait for the write and reload, then film the persisted block, not a toast."""
    # Opt-in pacing; shared scripts retain their original holds and scenes.
    saved_url = None

    def experiment_response(response, method):
        path = urlparse(response.url).path
        return (response.request.method == method
                and re.fullmatch(r"/api/proxy/[^/]+/api/v2/experiments/[0-9]+", path))

    def note_patch(response):
        nonlocal saved_url
        if not experiment_response(response, "PATCH"):
            return False
        saved_url = response.url
        return True

    hold_ms = 0 if compact else 400
    scroll_scene(page, control, settle_ms=0 if compact else 300)
    with ctx.wait_omitted(page):
        # Arm both listeners before clicking: the reload can follow PATCH at once.
        with page.expect_response(
                lambda r: experiment_response(r, "GET")
                and r.url == saved_url, timeout=30_000) as reloaded:
            with page.expect_response(
                    note_patch, timeout=30_000) as saved:
                tap(page, control, hold_ms=hold_ms)
            if saved.value.status != 200:
                raise RuntimeError("Note PATCH did not return 200")
            saved.value.finished()
        if reloaded.value.status != 200:
            raise RuntimeError("Note reload did not return 200")
        reloaded.value.finished()
        tap(page, button(page, "Show Note Content", "本文を表示", lang))
        note = page.locator('.note-content-body')
        label = note.get_by_text(f"{provenance} {ctx.ai_mark}", exact=True).last
        label.wait_for(state="visible")
        block = label.locator('..')
        if provenance == "🤖 Ask AI about Images":
            if ctx.text["question"] not in block.inner_text():
                raise RuntimeError("Saved Q&A is missing the question")
            answer = block.locator('p').last.inner_text()
            if not answer.startswith("A: ") or not answer[3:].strip():
                raise RuntimeError("Saved Q&A is missing the answer")
    # The note has its own scroll container. Reveal the saved block there first,
    # then position the page below the fixed controls for the final scene/PNG.
    label.evaluate("el => el.scrollIntoView({block:'start'})")
    scene(page, label, ms=150 if compact else 900)
    ctx.shot(page)
    page.wait_for_timeout(0 if compact else 650)
    return block


def ask(page, lang, ctx, *, output=False, compact=False):
    if compact:
        ctx.allow_wait_subtitle_overlap = True
    open_experiment(page, lang, ctx, hold_ms=0 if compact else 400)
    select_photos(page, ctx, ["P3"], hold_ms=0 if compact else 500)
    card = panel(page, lang, "qa")
    tap(page, card.get_by_text("P3.jpg", exact=True), hold_ms=0 if compact else 350)
    question = card.locator("textarea")
    question.fill("")
    if compact:
        tap(page, question)
        question.press_sequentially(ctx.text["question"], delay=5)
    else:
        ctx.type(page, question, "question")
    if output:
        tap(page, card.get_by_role("radio", name="Japanese" if lang == "en" else "英語", exact=True))
        tap(page, card.get_by_role("radio", name="English" if lang == "en" else "日本語", exact=True), hold_ms=0 if compact else 350)
    result = card.get_by_text("Answers" if lang == "en" else "回答", exact=True)
    ai_action(page, ctx, button(card, "Ask", "質問する", lang), result,
              hold_ms=0 if compact else 400, settle_ms=0 if compact else 300)
    return card, result


def compare(page, lang, ctx, task, *, compact=False):
    if compact:
        ctx.allow_wait_subtitle_overlap = True
    open_experiment(page, lang, ctx, hold_ms=0 if compact else 400)
    names = {"compare": ["P4", "P5"], "classify": ["P4", "P5", "P6"],
             "critique": ["P3", "P7"]}[task]
    select_photos(page, ctx, names, hold_ms=0 if compact else 500)
    card = panel(page, lang, "compare")
    for i, name in enumerate(names):
        label = card.get_by_text(name + ".jpg", exact=True)
        tap(page, label)
        tile = label.locator("../..")
        if i == len(names) - 1:
            tap(page, button(tile, "Subject", "対象", lang), hold_ms=0 if compact else 350)
        elif task == "classify":
            field = tile.locator('input[type="text"]')
            if compact:
                tap(page, field)
                field.press_sequentially(STRINGS[lang]["reference_labels"][i], delay=5)
            else:
                ctx.type(page, field, "reference_labels", index=i)
    task_names = {"compare": ("Compare (similarities / differences)", "比較（相違点・共通点）"),
                  "classify": ("Classify (identify the subject using labeled references)", "分類（ラベル付き参照で対象の種類を判定）"),
                  "critique": ("Critique (subject vs reference)", "批評（対象を参照基準で評価）")}
    tap(page, card.get_by_role("radio", name=task_names[task][0 if lang == "en" else 1], exact=True))
    if card.locator("textarea").input_value():
        raise RuntimeError("Extra instructions must stay empty")
    result = card.get_by_text("Result" if lang == "en" else "結果", exact=True)
    ai_action(page, ctx, button(card, "Run", "実行", lang), result,
              hold_ms=0 if compact else 400, settle_ms=0 if compact else 300)
    # Compact compare shows the persisted result below, avoiding a trip up to
    # the result heading and back down to Save before opening the note.
    if not compact or task != "compare":
        scene(page, result, ms=150 if compact else 650)
    save_note(page, lang, ctx, button(card, "Save to note", "ノートに保存", lang),
              "🔍 Compare & Critique", compact=compact)


def align_ocr_lines(values, canonical):
    """Monotone line alignment using both relative position and text similarity.

    Pairs contain source/notes indices; None denotes an extra/missing OCR line.
    Gaps allow later lines to stay aligned when OCR drops or duplicates a line.
    """
    n, m = len(values), len(canonical)
    costs = {(0, 0): 0}
    previous = {}
    for i in range(n + 1):
        for j in range(m + 1):
            if not (i or j):
                continue
            choices = []
            if i and j:
                similarity = SequenceMatcher(None, values[i - 1], canonical[j - 1],
                                             autojunk=False).ratio()
                position = abs((i - .5) / n - (j - .5) / m)
                choices.append((costs[i - 1, j - 1] + 1 - similarity + .25 * position,
                                i - 1, j - 1, (i - 1, j - 1)))
            if i:
                choices.append((costs[i - 1, j] + .7, i - 1, j, (i - 1, None)))
            if j:
                choices.append((costs[i, j - 1] + .7, i, j - 1, (None, j - 1)))
            best = min(choices, key=lambda choice: choice[0])
            costs[i, j], x, y, pair = best
            previous[i, j] = (x, y, pair)
    aligned = []
    i, j = n, m
    while i or j:
        i, j, pair = previous[i, j]
        aligned.append(pair)
    return list(reversed(aligned))


def apply_ocr_changes(value, changes):
    """Apply nonoverlapping edits to original Python character offsets."""
    for start, end, replacement in sorted(changes, key=lambda item: item[0], reverse=True):
        value = value[:start] + replacement + value[end:]
    return value


def ocr_word_changes(value, target):
    """Use at most three word edits if they reproduce the exact notes line.

    Whitespace-only differences and more fragmented edits use the whole line.
    """
    if value == target:
        return []
    source = list(re.finditer(r'\S+', value))
    words = list(re.finditer(r'\S+', target))
    diff = SequenceMatcher(None, [m.group() for m in source],
                           [m.group() for m in words], autojunk=False)
    changes = []
    for tag, a, b, c, d in diff.get_opcodes():
        if tag == 'equal':
            continue
        start = source[a].start() if a < len(source) else len(value)
        end = source[b - 1].end() if b > a else start
        replacement = target[words[c].start():words[d - 1].end()] if d > c else ''
        if tag == 'insert':
            replacement = replacement + ' ' if a < len(source) else ' ' + replacement
        elif tag == 'delete':
            if b < len(source):
                end = source[b].start()
            elif a:
                start = source[a - 1].end()
        changes.append((start, end, replacement))
    if len(changes) <= 3 and apply_ocr_changes(value, changes) == target:
        return changes
    return [(0, len(value), target)]


def verify_ocr_body(body, canonical):
    """Reject any remaining mismatch, reporting the nonempty line and its text."""
    actual = [line for line in body.splitlines() if line.strip()]
    expected = [line for line in canonical if line.strip()]
    for i in range(max(len(actual), len(expected))):
        value = actual[i] if i < len(actual) else None
        target = expected[i] if i < len(expected) else None
        if value != target:
            raise RuntimeError(f'OCR body line {i + 1}: got {value!r}; expected {target!r}')


def ocr_changes(title, date, body, text):
    """Plan exact notes corrections, with a hard limit of twelve UI edits.

    Each edit is (field index in title/date/body order, start, end, replacement).
    Missing/extra line runs are repaired together with their following line.
    No partial plan may reach the save action.
    """
    from notes import normalized_note_date

    changes = []
    if title != text['note_title']:
        changes.append((0, 0, len(title), text['note_title']))
    normalized_date = normalized_note_date(text['note_p1'])
    if date != normalized_date:
        changes.append((1, 0, len(date), normalized_date))
    canonical = [line for line in text['note_p1'] if line.strip()]
    lines = []
    offset = 0
    for raw in body.splitlines(keepends=True):
        value = raw.rstrip('\r\n')
        if value.strip():
            lines.append((offset, offset + len(value), value))
        offset += len(raw)
    body_changes = []
    pending_source, pending_target = [], []
    for source, target in align_ocr_lines([line[2] for line in lines], canonical):
        if source is not None:
            pending_source.append(source)
        if target is not None:
            pending_target.append(target)
        if source is None or target is None:
            continue
        start, end, value = lines[source]
        if len(pending_source) == len(pending_target) == 1:
            target_value = canonical[target]
            edits = [(2, start + a, start + b, replacement)
                     for a, b, replacement in ocr_word_changes(value, target_value)]
        else:
            start = lines[pending_source[0]][0]
            target_value = '\n'.join(canonical[j] for j in pending_target)
            edits = [(2, start, end, target_value)]
        if edits:
            body_changes.extend(edits)
        pending_source, pending_target = [], []
    if pending_source or pending_target:
        start = lines[pending_source[0]][0] if pending_source else len(body)
        replacement = '\n'.join(canonical[j] for j in pending_target)
        if replacement and start and not body[:start].endswith(('\n', '\r')):
            replacement = '\n' + replacement
        edit = (2, start, len(body), replacement)
        body_changes.append(edit)
    changes.extend(body_changes)
    if len(changes) > 12:
        raise RuntimeError(f'OCR needs {len(changes)} corrections (limit 12); review required')
    verify_ocr_body(apply_ocr_changes(body, [edit[1:] for edit in changes if edit[0] == 2]), canonical)
    return changes


def correct_ocr(page, card, ctx):
    # Other textareas hold extracted reagents, instruments and conditions.
    inputs = card.locator('input[type="text"]').all()
    areas = [inputs[0], inputs[1], card.locator('textarea').first]
    originals = [area.input_value() for area in areas]
    changes = ocr_changes(*originals, ctx.text)
    last_area = areas[0]
    for field_index in dict.fromkeys(change[0] for change in changes):
        area = areas[field_index]
        # Focus once per field without the shared tap helper's waits.
        area.scroll_into_view_if_needed()
        area.click()
        for _, start, end, replacement in sorted(
                (change for change in changes if change[0] == field_index),
                key=lambda change: change[1], reverse=True):
            original = originals[field_index]
            area.evaluate('(el, r) => { el.focus(); el.setSelectionRange(...r); }',
                          [len(original[:pos].encode('utf-16-le')) // 2 for pos in (start, end)])
            if replacement:
                area.press_sequentially(replacement, delay=5)
            else:
                area.press('Backspace')
        last_area = area
    verify_ocr_body(areas[2].input_value(), ctx.text['note_p1'])
    from notes import normalized_note_date
    for area, target, name in ((areas[0], ctx.text['note_title'], 'title'),
                               (areas[1], normalized_note_date(ctx.text['note_p1']), 'date')):
        if area.input_value() != target:
            raise RuntimeError(f'OCR {name} does not match notes: {area.input_value()!r}')
    scene(page, last_area, ms=150)
    return len(changes)


def setup_lazy(context, lang, ctx):
    """API preparation before page/video creation; only isolated demo origin."""
    api = ctx.elab_url + '/api/v2/'
    headers = {"Authorization": ctx.api_key, "Accept": "application/json"}

    def request(method, path, **kwargs):
        response = getattr(context.request, method)(api + path, headers=headers, **kwargs)
        if not response.ok:
            raise RuntimeError("Lazy-note demo API setup failed")
        return response

    experiments = request('get', 'experiments?limit=100').json()
    matches = [e for e in experiments if e['title'] == STRINGS[lang]['experiments'][1]]
    if len(matches) != 1:
        raise RuntimeError("Expected one Demo experiment 2")
    eid = matches[0]['id']
    base = f'experiments/{eid}'
    body = request('get', base).json().get('body', '')
    for i in range(15):
        photo = ctx.photo(f'P{3 + i % 5}')
        request('post', base + '/uploads', multipart={
            'file': {'name': photo.name, 'mimeType': 'image/jpeg', 'buffer': photo.read_bytes()}})
        # eLabFTW may return only a Location header for a new upload.
        uploads = request('get', base + '/uploads').json()
        upload = max(uploads, key=lambda u: int(u['id']))
        name = escape(upload['long_name'], quote=True)
        real = escape(upload['real_name'], quote=True)
        body += (f'<p><img src="app/download.php?f={name}" alt="{real}" '
                 'style="height: 256px !important; width: auto !important; max-width: none !important; '
                 'display: inline-block; vertical-align: top;" /></p>')
    request('patch', base, data={'body': body})
