"""Generate and copy a throwaway key in the genuine eLabFTW user panel."""
import os
from pathlib import Path
import re
import time

from elab import FE, ElabCaptureError, measure_elab, measure_elab_scroll
from helpers import choose, scroll_scene, tap

ALLOW_ELAB = True
FEATURE = "API key"
EXPORT_OPTIONS = {"duration_range": (5, 15)}


def run(page, lang, ctx):
    page.goto(FE + "/ucp.php?tab=4", wait_until="domcontentloaded")
    measure_elab_scroll(page, ctx)
    # Confirmed at eLabFTW 6.0.9 and 6.1.0: ucp.html: API keys is tab 3; no translated labels.
    tab = page.locator('button[data-action="switch-tab"][data-tabtarget="3"]')
    tap(page, tab)
    field = page.locator('input#apikeyName')
    field.wait_for(state="visible")
    scroll_scene(page, field, top=80)
    page.evaluate("document.fonts.ready")
    measure_elab(page, ctx)
    # Page creation starts video: discard BenchLens, navigation and tab setup.
    # Hold a settled frame before choosing the cut boundary (video frame cadence).
    page.wait_for_timeout(180)
    ctx.add_cut(0, time.monotonic() - ctx.video_started)
    ctx.subtitle(page, "(eLabFTW screen)", "(eLabFTW の画面)", 1600)
    page.wait_for_timeout(1700)
    ctx.type(page, field, "api_key_name")
    permissions = page.locator('select#apikeyCanwrite')
    # Select by the existing Read/Write option's value, independent of translation.
    # eLabFTW uses 0/1 for the canwrite column; refuse a changed option set.
    if set(permissions.locator('option').evaluate_all('els => els.map(e => e.value)')) != {'0', '1'}:
        raise RuntimeError("API key permissions options changed")
    choose(page, permissions, value="1")
    tap(page, page.locator('button[data-action="create-apikey"]'), hold_ms=350)
    copy = page.locator('button[data-action="copy-to-clipboard"][data-target="newApiKeyInput"]')
    copy.wait_for(state="visible")
    key_field = page.locator('input#newApiKeyInput')
    page.wait_for_function("() => document.querySelector('#newApiKeyInput').value.length > 0")
    key = key_field.input_value()
    if not re.fullmatch(r'[A-Za-z0-9_-]{32,}', key):
        raise RuntimeError("Generated demo key field could not be identified")
    # /out is demo/out in Docker. Keep secret values outside Git and console logs.
    values = Path('/out/api-key-values.txt')
    fd = os.open(values, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    with os.fdopen(fd, 'a') as output:
        output.write(f'{lang} {key}\n')
    scroll_scene(page, page.locator("#newApiKeyInputGroup"), top=64)
    tap(page, copy, hold_ms=700)
    if page.evaluate("navigator.clipboard.readText()") != key:
        raise RuntimeError("Generated demo key was not copied")
    # Align the surrounding warning above the key and copy control in the PNG.
    scroll_scene(page, page.locator("#newApiKeyInputGroup"), top=64)
    measure_elab(page, ctx)
    # Require all three real controls in the retained viewport, including the existing-key table.
    table = page.locator('table').filter(has_text=ctx.text['api_key_name'])
    if table.count() != 1:
        raise ElabCaptureError("Could not identify the API key table")
    required = [key_field, copy, table]
    # Keep the header clear, and scroll the union of the controls into the available height.
    for _ in range(3):
        bounds = [el.bounding_box() for el in required]
        if any(b is None for b in bounds):
            raise ElabCaptureError("Missing API key controls")
        top = min(b['y'] for b in bounds)
        bottom = max(b['y'] + b['height'] for b in bounds)
        lo, hi = ctx.elab_crop_top + 8, 844 - ctx.elab_crop_bottom - 8
        if top >= lo and bottom <= hi:
            break
        if bottom - top > hi - lo:
            raise ElabCaptureError("API key controls do not fit after footer crop")
        page.evaluate('(dy) => window.scrollBy(0, dy)', bottom - hi if bottom > hi else top - lo)
        page.wait_for_timeout(300)
        measure_elab(page, ctx)
    else:
        raise ElabCaptureError("API key controls remain outside footer crop")
    ctx.shot(page)
    page.wait_for_timeout(1600)
    measure_elab(page, ctx)
    # A later footer measurement may enlarge the crop used for both PNG and video.
    for control in required:
        b = control.bounding_box()
        if b is None or b['y'] < ctx.elab_crop_top or b['y'] + b['height'] > 844 - ctx.elab_crop_bottom:
            raise ElabCaptureError("API key controls clipped at final hold")
