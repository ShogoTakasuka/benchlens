"""Discover scripts/<id>.py; one fresh BrowserContext per id/language."""
import argparse
from datetime import datetime
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import sys
import time
from zoneinfo import ZoneInfo

from elab import (ELAB_NOTICE, FONT_START, FONT_END, is_elab_url, install_elab_observer,
                  login_cookies, measure_elab, check_top_band,
                  verify_elab_fonts, ElabCaptureError)

HERE = Path(__file__).resolve().parent
SEED_NOTE = "データ(demo/seed)を変えた時は、実験の一覧などデータが映る id(connect、experiments、extras-lang、placement)を、アプリの変更の有無(stale-ids.py)とは別に撮り直す。"

SAMPLE_NOTE = "試料の名前(Homo-X、Homo-Y、XY-50)とノートの内容は、デモのための架空のもので、実際の試料の中身を表さない。"


def scripts():
    return {p.stem: p for p in sorted((HERE / "scripts").glob("*.py"))
            if re.fullmatch(r"[a-z][a-z0-9-]*", p.stem)}


def selection(raw, allowed):
    values = raw.split(",") if raw is not None else list(allowed)
    if not values or any(v not in allowed for v in values) or len(values) != len(set(values)):
        raise ValueError("Unknown or duplicate id/language")
    return values


def manifest(media, out, *, updated=None):
    path = media / "MEDIA.md"
    existing = {}
    tail = ""
    original = ""
    if path.exists():
        original = path.read_text()
        original_lines = original.splitlines()
        last_row = None
        for number, line in enumerate(original_lines):
            cells = [cell.strip() for cell in line.strip("|").split("|")]
            if line.startswith("| ") and len(cells) == 9 and cells[1] in ("en", "ja"):
                existing[(cells[0], cells[1])] = line
                last_row = number
        if last_row is not None:
            tail = "\n".join(original_lines[last_row + 1:])
    rows = json.loads((out / "capture-report.json").read_text())

    for r in rows:
        if r["status"] == "ok" and not r.get("preview", True) and not any(p["source"] == "placeholder" for p in r["photos"]) and (updated is None or (r["id"], r["lang"]) in updated):
            ident, lang = r["id"], r["lang"]
            files = r.get("files", [f"{ident}.gif", f"{ident}.png"])
            if ident == "upload":
                files = [name for name in files if name != "upload-elabftw.png"]
            links = ", ".join(f"[{name}]({lang}/{name})" for name in files)
            photos = ", ".join(p["name"] for p in r["photos"]) or "なし"
            model = r.get("ai_model") or "未使用"
            existing[(ident, lang)] = (f"| {ident} | {lang} | {r['feature']} | {links} | {photos} | "
                                      f"{r['captured_at']} | {r['app_version']} | {model} | {r.get('omitted_wait_seconds', 0):.3f} 秒 |")
            if ident == "upload" and "upload-elabftw.png" in r.get("files", []):
                existing[("upload-elabftw", lang)] = (
                    f"| upload-elabftw | {lang} | eLabFTW uploaded images | "
                    f"[upload-elabftw.png]({lang}/upload-elabftw.png) | {photos} | "
                    f"{r['captured_at']} | {r['app_version']} | {model} | 0.000 秒 |")
    # Keep per-take evidence even when another id is recaptured later.
    font_records = {}
    match = re.search(re.escape(FONT_START) + r"(.*?)" + re.escape(FONT_END), original, re.S)
    if match:
        for line in match[1].splitlines():
            if line.startswith("- ") and ": " in line:
                key, value = line[2:].split(": ", 1)
                font_records[key] = value
    tail = re.sub(re.escape(FONT_START) + r".*?" + re.escape(FONT_END), "", tail, flags=re.S)
    for r in rows:
        if (r["status"] == "ok" and not r.get("preview", True) and r.get("elab_screens")
                and (updated is None or (r["id"], r["lang"]) in updated)):
            font_records[f"{r['id']}/{r['lang']}"] = ", ".join(r["elab_font_families"])
    font_note = (FONT_START + "\n撮影で実際に検出された family (report の elab_font_families):\n"
                 + ("\n".join(f"- {key}: {value}" for key, value in sorted(font_records.items()))
                    or "未撮影。実測後に記録します。") + "\n" + FONT_END)
    tail = tail.replace(ELAB_NOTICE, "")
    # A fixed note, independent of the preserved free-form/environment notes.
    tail = "\n".join(line for line in tail.splitlines() if line not in (SEED_NOTE, SAMPLE_NOTE))
    lines = ["# デモ素材の一覧", "", SEED_NOTE, "", SAMPLE_NOTE, "", ELAB_NOTICE, "", font_note, "",
             "| id | 言語 | 機能 | ファイル | 使った写真 | 撮影日 | アプリの版 | AI のモデル名 | 省いた待ち時間 |",
             "| --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    lines.extend(existing[key] for key in sorted(existing))
    path.write_text("\n".join(lines) + "\n" + (tail + "\n" if tail else ""))


def wait_for_ai(api, ctx):
    """Probe Ollama readiness without sharing the filmed account's cookies."""
    from playwright.sync_api import Error as PlaywrightError
    from helpers import DemoApiError

    deadline = time.monotonic() + 120
    last = {}
    while (remaining := deadline - time.monotonic()) > 0:
        started = time.monotonic()
        try:
            response = api.get(ctx.url + "/api/llm/choices?notices=1",
                               timeout=min(5, remaining) * 1000)
            if response.ok:
                rows = response.json()["choices"]
                ollama = next((row for row in rows if row["id"] == "ollama"), {})
                last = {key: ollama.get(key) for key in ("available", "default", "model")}
                for key in ("reason", "notice"):
                    last[key] = (ollama.get(key) or {}).get("code")
                if (last["available"] is True and last["default"] is True
                        and last["model"] == ctx.expected_model and not last["notice"]):
                    print(f"BenchLens Ollama ready: {last}", flush=True)
                    return
            else:
                last = {"http_status": response.status}
        except (PlaywrightError, ValueError, KeyError) as error:
            last = {"error": type(error).__name__}
        print(f"Waiting for BenchLens Ollama: {last}", flush=True)
        time.sleep(max(0, min(started + 5, deadline) - time.monotonic()))
    raise DemoApiError(f"BenchLens Ollama not ready within 120s: {last}")


def prepare_accounts(playwright, context, ctx, ident):
    from helpers import setup_accounts, setup_session

    api = playwright.request.new_context()
    try:
        ordinary_status = {"accounts": None, "manage-users": "pending"}.get(ident, "active")
        setup_accounts(api, ctx, ctx.url, ordinary_status=ordinary_status)
        wait_for_ai(api, ctx)
    finally:
        api.dispose()
    if ident == "manage-users":
        setup_session(context, ctx, admin=True)
    elif ident not in ("accounts", "connect"):
        setup_session(context, ctx, connect=ident != "accounts-delete")
    if ident == "ai-off":
        api = playwright.request.new_context()
        try:
            setup_accounts(api, ctx, ctx.url_noai, ordinary_status="active")
        finally:
            api.dispose()
        setup_session(context, ctx, url=ctx.url_noai)


def capture_one(browser, script, ident, lang, media, out, *, playwright):
    from elab import crop_still
    from export import export_video, normalize_cuts, report_update
    from ai_timing import ai_missing_frames_removed
    from fonts_check import verify_noto_fonts
    from helpers import (CaptureContext, TAP_SCRIPT, demo_origin,
                         install_ai_guard, check_ai_pages)
    ctx = CaptureContext(demo_origin(os.environ["DEMO_APP_URL"], "benchlens:8081"),
                         demo_origin(os.environ["DEMO_ELAB_URL"], "elabftw-demo:8080"),
                         os.environ["DEMO_APP_PASSWORD"], os.environ["DEMO_API_KEY"], lang)
    config = json.loads(Path("/demo-llm-config.json").read_text())
    ctx.expected_model = next(row["model"] for row in config["mouths"] if row["id"] == config["default"])
    from notes import load_notes
    from ids import PHOTO_IDS
    _, notes_preview = load_notes(lang)
    notes_preview = notes_preview and ident in PHOTO_IDS
    ctx.url_noai = demo_origin(os.environ["DEMO_APP_URL_NOAI"], "benchlens-noai:8081")
    allow_elab = getattr(script, "ALLOW_ELAB", False)
    has_elab = allow_elab or getattr(script, "ELAB_STILL", False)
    target = out / lang / ident
    target.mkdir(parents=True, exist_ok=True)
    ctx.shot_path = target / "capture.png"
    ctx.static_only = getattr(script, "STILLS_ONLY", False)
    ctx.no_still = getattr(script, "NO_STILL", False)
    if ctx.static_only and ctx.no_still:
        raise ValueError("STILLS_ONLY and NO_STILL are mutually exclusive")
    entry = {"id": ident, "lang": lang, "status": "failed", "phase": "setup",
             "captured_at": datetime.now(ZoneInfo("Asia/Tokyo")).isoformat(timespec="seconds"),
             "app_version": os.environ.get("DEMO_APP_VERSION", "unknown"),
             "feature": getattr(script, "FEATURE", ident), "photos": [], "ai_model": None, "preview": True,
             "omitted_wait_seconds": 0, "ai_enabled": True, "ai_buttons_checked": False,
             "ai_missing_frames_removed": False}
    if has_elab:
        entry.update(elab_screens=True, elab_font_families=[])
    entry["capture_environment"] = json.loads((out / "capture-env-current.json").read_text())
    report_update(out, entry)
    context = browser.new_context(viewport={"width": 390, "height": 844},
                                  device_scale_factor=2, ignore_https_errors=True,
                                  locale="en-US" if lang == "en" else "ja-JP",
                                  timezone_id="Asia/Tokyo", service_workers="block",
                                  **({} if ctx.static_only else {"record_video_dir": str(target),
                                     "record_video_size": {"width": 390, "height": 844}}))
    context.set_default_timeout(30_000)
    if has_elab:
        install_elab_observer(context, ctx)
    ai_guard = install_ai_guard(context, ctx.url_noai)
    context.add_init_script(TAP_SCRIPT)
    # The actual app preference, installed before its first render/video frame.
    context.add_init_script("localStorage.setItem('app_lang', " + json.dumps(lang) + ");")
    try:
        prepare_accounts(playwright, context, ctx, ident)
        if has_elab:
            from elab import FE
            context.add_cookies(login_cookies(browser, os.environ["DEMO_ELAB_PASSWORD"]))
            context.grant_permissions(["clipboard-read", "clipboard-write"], origin=FE)
        if hasattr(script, "setup"):
            script.setup(context, lang, ctx)
        entry["phase"] = "capture"
        report_update(out, entry)
        ctx.video_started = time.monotonic()
        ctx.page_created_epoch = time.time()
        page = context.new_page()
        ctx.page_created_latest_epoch = time.time()
        # Genuine HTTPS navigation only; never rewrite responses.
        def navigation_guard(route):
            url = route.request.url
            if allow_elab and is_elab_url(url):
                route.continue_()
            elif route.request.is_navigation_request() and not any(
                    url.startswith(origin + "/") for origin in (ctx.url, ctx.url_noai) if origin):
                route.abort()
            else:
                route.continue_()
        page.route("**/*", navigation_guard)
        page.goto(ctx.url + "/", wait_until="domcontentloaded")
        # index.html has #loading-fallback; App's loading branch has no app-container.
        # Read the actual DOM without changing the page or its startup timing.
        page.wait_for_function("""() => {
            const root = document.querySelector('#root');
            return root && root.childElementCount > 0 && root.innerText.trim() &&
                !document.body.innerText.includes('Loading BenchLens') &&
                !document.querySelector('#loading-fallback') &&
                root.querySelector('.app-container');
        }""")
        page.evaluate("document.fonts.ready")
        if not ctx.static_only:
            ctx.add_cut(0, time.monotonic() - ctx.video_started - 0.05)
        try:
            script.run(page, lang, ctx)
        except Exception:
            if os.environ.get("DEMO_DEBUG") == "1":
                # Local debugging only (the screenshot may show typed throwaway demo values).
                page.screenshot(path=str(out / "debug-failure.png"), full_page=False)
            raise
        from ids import PHOTO_IDS, AI_IDS
        if ident in PHOTO_IDS and not ctx.used_photos:
            raise ValueError("Photo scripts must resolve their inputs through ctx.photo()")
        if ident in AI_IDS and not ctx.ai_model:
            raise ValueError("AI scripts must record ctx.ai_model")
        entry.update(photos=ctx.used_photos, ai_model=ctx.ai_model,
                     preview=notes_preview or any(p["source"] == "placeholder" for p in ctx.used_photos),
                     omitted_wait_seconds=round(sum(b-a for a,b in ctx.cuts), 3))
        # Marker naturally expires; no app CSS, content, or timing is altered.
        page.wait_for_timeout(350)
        if is_elab_url(page.url):
            measure_elab(page, ctx)
            ctx.elab_font_families = sorted(set(ctx.elab_font_families) | set(verify_elab_fonts(page, ctx.elab_crop_top, ctx.elab_crop_bottom)))
            entry["font_families"] = []
        else:
            entry["font_families"] = verify_noto_fonts(page)
        if not ctx.shot_taken and not ctx.static_only and not ctx.no_still:
            ctx.shot(page)
        entry["font_families"] = sorted(set(entry["font_families"]) | set(ctx.shot_fonts))
        video = None if ctx.static_only else page.video
        check_ai_pages(context, ctx.url_noai, ai_guard)
        page.close()  # End the main recording before preparing any extra PNG.
        if hasattr(script, "after_video"):
            script.after_video(context, lang, ctx)
    finally:
        entry.update(photos=ctx.used_photos, ai_model=ctx.ai_model,
                     preview=notes_preview or any(p["source"] == "placeholder" for p in ctx.used_photos),
                     omitted_wait_seconds=round(sum(b-a for a,b in ctx.cuts), 3))
        try:
            if ctx.elab_layout_errors:
                raise ElabCaptureError(ctx.elab_layout_errors[0])
            check_ai_pages(context, ctx.url_noai, ai_guard)
        finally:
            if has_elab:
                entry["elab_font_families"] = ctx.elab_font_families
                entry["elab_crop_top"] = ctx.elab_crop_top
                entry["elab_crop_bottom"] = ctx.elab_crop_bottom
                entry["elab_footer_measurements"] = ctx.elab_footer_measurements
                entry["elab_nav_measurements"] = ctx.elab_measurements
                entry["elab_nav_colors"] = ctx.elab_nav_colors
            entry["ai_buttons_checked"] = ai_guard["checked"]
            entry["ai_missing_frames_removed"] = (
                ctx.page_created_epoch is not None and
                (ctx.static_only or ai_missing_frames_removed(
                    [interval for document in ai_guard["intervals"].values()
                     for interval in document], ctx.page_created_epoch, ctx.cuts,
                    ctx.page_created_latest_epoch)))
            report_update(out, entry)
            context.close()
    if not entry["ai_missing_frames_removed"] and os.environ.get("DEMO_DEBUG") == "1":
        rel = [[(round(a/1000 - ctx.page_created_epoch, 2), round(b/1000 - ctx.page_created_epoch, 2)) for a, b in iv]
               for iv in ai_guard["intervals"].values()]
        print("DEBUG missing intervals (video s):", rel, "cuts:", [(round(a, 2), round(b, 2)) for a, b in ctx.cuts], "epoch", ctx.page_created_epoch)
    if not entry["ai_missing_frames_removed"]:
        from helpers import AiButtonsError
        raise AiButtonsError("Missing AI button frames remain outside video cuts")
    entry["phase"] = "export"
    report_update(out, entry)
    for path in ctx.elab_shots:
        crop_still(path, ctx.elab_crop_top, ctx.elab_nav_colors, ctx.elab_crop_bottom)
    if ctx.static_only:
        if not ctx.static_shots:
            raise ValueError("STILLS_ONLY requires named PNGs")
        if ident == "ai-off" and set(ctx.static_shots) != {"disabled", "enabled"}:
            raise ValueError("ai-off requires disabled and enabled PNGs")
        dest = out / "preview" / lang if entry["preview"] else media / lang
        dest.mkdir(parents=True, exist_ok=True)
        for name, path in ctx.static_shots.items():
            shutil.copyfile(path, dest / path.name)
        entry.update(status="ok", phase="done", stills=[ctx.static_shots[name].name for name in sorted(ctx.static_shots)],
                     files=[ctx.static_shots[name].name for name in sorted(ctx.static_shots)])
        report_update(out, entry)
        if not entry["preview"]:
            manifest(media, out, updated={(ident, lang)})
        print(f"{ident}/{lang}: {len(ctx.static_shots)} static PNGs")
        return
    try:
        ctx.cuts[:] = normalize_cuts(ctx.cuts)
        options = dict(getattr(script, "EXPORT_OPTIONS", {}))
        if ident == "placement" and ctx.cuts:
            # Keep the original 10–12s upper bound; permit time removed by cuts.
            low, high = options.get("duration_range", (10, 12))
            options["duration_range"] = (max(5, low - sum(b-a for a, b in ctx.cuts)), high)
        stats, gif, mp4 = export_video(video.path(), target, cuts=ctx.cuts, crop_top=ctx.elab_crop_top if allow_elab else 0,
                                       crop_bottom=ctx.elab_crop_bottom if allow_elab else 0, **options)
        if allow_elab:
            check_top_band(mp4, ctx.elab_nav_colors, video=True)
            check_top_band(gif, ctx.elab_nav_colors, video=True)
    except ValueError as error:
        # Encoder validation contains no input credentials or Playwright logs.
        print(str(error), file=sys.stderr)
        raise
    dest = out / "preview" / lang if entry["preview"] else media / lang
    dest.mkdir(parents=True, exist_ok=True)
    if not ctx.no_still:
        shutil.copyfile(target / "capture.png", dest / f"{ident}.png")
    shutil.copyfile(gif, dest / f"{ident}.gif")
    shutil.copyfile(mp4, (dest if entry["preview"] else out / lang) / f"{ident}.mp4")
    for path in ctx.static_shots.values():
        shutil.copyfile(path, dest / path.name)
    entry.update(stats, status="ok", phase="done",
                 files=[f"{ident}.gif"] + ([] if ctx.no_still else [f"{ident}.png"])
                       + [path.name for path in ctx.static_shots.values()])
    report_update(out, entry)
    if not entry["preview"]:
        manifest(media, out, updated={(ident, lang)})
    print(f"{ident}/{lang}: {stats['duration_seconds']}s, {stats['gif_bytes']} bytes, {stats['fps']} fps")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ids", help="comma-separated registered IDs (default: all)")
    parser.add_argument("--langs", help="en,ja (default: both)")
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--matrix", action="store_true", help="print validated id/language pairs; no browser needed")
    args = parser.parse_args()
    available = scripts()
    try:
        ids, langs = selection(args.ids, available), selection(args.langs, ("en", "ja"))
    except ValueError as error:
        parser.error(str(error))
    if args.list:
        print(",".join(available))
        return
    if args.matrix:
        for ident in ids:
            for lang in langs:
                print(ident, lang)
        return
    from helpers import FixedOverlapError, AiButtonsError, DemoApiError
    from fonts_check import NonNotoFontError
    from playwright.sync_api import sync_playwright
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            for ident in ids:
                spec = importlib.util.spec_from_file_location("demo_script_" + ident.replace("-", "_"), available[ident])
                script = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(script)
                for lang in langs:
                    try:
                        capture_one(browser, script, ident, lang, Path("/media"), Path("/out"),
                                    playwright=playwright)
                    except Exception as error:
                        # Playwright exceptions can include typed credentials. No traces,
                        # HAR, debug screenshots, or exception messages are published.
                        print(f"FAILED {ident}/{lang}: {type(error).__name__}; see capture-report.json phase", file=sys.stderr)
                        if isinstance(error, (NonNotoFontError, FixedOverlapError, AiButtonsError, DemoApiError, ElabCaptureError)):
                            print(str(error), file=sys.stderr)
                        if os.environ.get("DEMO_DEBUG") == "1":
                            # Local debugging only: the text may contain typed (throwaway demo) values.
                            import traceback
                            traceback.print_exc()
                        raise SystemExit(1) from None
        finally:
            browser.close()


if __name__ == "__main__":
    main()
