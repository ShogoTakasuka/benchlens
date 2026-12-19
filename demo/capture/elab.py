"""Read-only checks and spatial cropping for genuine demo eLabFTW screens."""
import json
import math
import re
import subprocess
from urllib.parse import urlsplit

FE = "https://elabftw-demo:8080"

ELAB_NOTICE = (
    "api-key と upload には eLabFTW(Deltablot SASU、AGPL-3.0)の画面が含まれます。\n"
    "Lato: SIL OFL 1.1、Copyright (c) 2010-2014 Łukasz Dziedzic with Reserved Font Name Lato、"
    "eLabFTW 6.0.9 と 6.1.0 で同梱を確認。\n"
    "Font Awesome Free 6.4.2 by @fontawesome - https://fontawesome.com、"
    "License https://fontawesome.com/license/free (Icons: CC BY 4.0, Fonts: SIL OFL 1.1, Code: MIT)。\n"
    "eLabFTW 6.0.9 と 6.1.0(2026-12-01)の web/assets/ の main.min.css と fonts/OFL.txt で確認。\n"
    "Font Awesome Brands のアイコン(GitHub のロゴを含む)はフッタごと切り落として映しません。"
)
FONT_START = "<!-- elab-fonts -->"
FONT_END = "<!-- /elab-fonts -->"


class ElabCaptureError(RuntimeError):
    """Policy failures contain fixed selectors/family names, never credentials."""


def is_elab_url(url):
    parsed = urlsplit(url)
    return (parsed.scheme, parsed.netloc) == ("https", "elabftw-demo:8080")


def allowed_font(family):
    # CDP platform-font names carry the style (e.g. "Lato Regular", "Font Awesome 6 Free Solid").
    return bool("Noto" in family
                or re.fullmatch(r"Lato( (Regular|Bold|Italic|Bold Italic|Black|Black Italic))?", family)
                or re.fullmatch(r"Font Awesome 6 (Free|Brands)( (Regular|Solid))?", family))


def check_font_families(families):
    families = sorted(set(families))
    invalid = [f for f in families if not allowed_font(f)]
    if invalid:
        raise ElabCaptureError("Unapproved eLabFTW font families: " + ", ".join(invalid))
    if not families:
        raise ElabCaptureError("No rendered fonts found in eLabFTW scene")
    return families


def cropped_height(crop_top, scale=1, crop_bottom=0):
    if (type(crop_top) is not int or type(crop_bottom) is not int
            or min(crop_top, crop_bottom) < 0 or crop_top + crop_bottom >= 844
            or scale not in (1, 2)):
        raise ValueError("Invalid crop bounds or scale")
    return (844 - crop_top - crop_bottom) * scale


def footer_crop_bottom(footers):
    """Round outward; only a visible intersection with the viewport counts."""
    return max((844 - max(0, math.floor(f['top'])) for f in footers
                if logo_in_retained_area(f, 0)), default=0)


def color_near(a, b, threshold=45):
    """Euclidean RGB distance; conservative guard against a surviving dark band."""
    return math.dist(a, b) <= threshold


def logo_in_retained_area(element, crop_top, crop_bottom=0):
    """A partially crossing logo also counts; offscreen/hidden images do not."""
    return (element["visible"] and element["right"] > 0 and element["left"] < 390
            and element["bottom"] > crop_top and element["top"] < 844 - crop_bottom)


# Observe layout only. No style, DOM or response changes.
LAYOUT_SCRIPT = r'''() => {
  const nav = document.querySelector('nav#main-navbar');
  if (!nav) throw new Error('Missing eLabFTW navbar');
  const bottom = Math.ceil(nav.getBoundingClientRect().bottom);
  const color = getComputedStyle(nav).backgroundColor;
  const box = el => {
    const r = el.getBoundingClientRect();
    let visible = r.width > 0 && r.height > 0 && el.getClientRects().length > 0;
    for (let p = el; p; p = p.parentElement) {
      const s = getComputedStyle(p);
      if (s.display === 'none' || s.visibility === 'hidden' || s.visibility === 'collapse' ||
          Number(s.opacity) === 0) visible = false;
    }
    return {selector: el.tagName + (el.id ? '#'+el.id : '') +
      (el.getAttribute('class') ? '.'+el.getAttribute('class') : ''),
      visible, top:r.top, bottom:r.bottom, left:r.left, right:r.right};
  };
  let footerNodes = [...document.querySelectorAll('footer')];
  if (!footerNodes.length) {
    // Smallest block containing the credit; ascend until its icon links are included.
    const credits = [...document.querySelectorAll('body *')].filter(el =>
      /Powered by/i.test(el.textContent || '') &&
      ![...el.children].some(c => /Powered by/i.test(c.textContent || '')));
    footerNodes = credits.map(el => {
      while (el.parentElement && el.parentElement !== document.body &&
             !el.querySelector('.fa-brands,.fab,.fa-solid')) el = el.parentElement;
      return el;
    }).sort((a,b) => b.getBoundingClientRect().top - a.getBoundingClientRect().top).slice(0,1);
  }
  const logos = [...document.querySelectorAll('*')].filter(el => {
    const attrs = ['src','class','alt','id','aria-label','data-icon','href','xlink:href'].map(k => el.getAttribute(k) || '').join(' ');
    const styles = [getComputedStyle(el), getComputedStyle(el, '::before'), getComputedStyle(el, '::after')];
    return (el.tagName.toLowerCase() === 'img' && /logo|brand/i.test(attrs)) ||
      (el.closest('svg') && /logo|brand|github|gitlab|octocat/i.test(attrs + ' ' + (el.textContent || ''))) ||
      /(?:^|\s)(?:fa-brands|fab)(?:\s|$)/.test(el.getAttribute('class') || '') ||
      styles.some(s => /Font Awesome 6 Brands/i.test(s.fontFamily));
  }).map(box);
  const footers = footerNodes.flatMap(el => [el, ...el.querySelectorAll('.fa-brands,.fab,.fa-solid,a')]).map(box);
  return {bottom, color, logos, footers};
}'''


def inspect_elab(page):
    record = page.evaluate(LAYOUT_SCRIPT)
    # eLabFTW auto-hides the sticky bar while scrolling down: bottom == 0 is a hidden bar (valid);
    # the crop height comes from the visible measurements (max), checked > 0 by the caller.
    if not 0 <= record['bottom'] < 844:
        raise ElabCaptureError("Invalid eLabFTW navbar bottom")
    match = re.fullmatch(r'rgba?\((\d+),\s*(\d+),\s*(\d+)(?:,\s*1)?\)', record['color'])
    if not match:
        raise ElabCaptureError("Navbar background must be opaque RGB")
    record['rgb'] = tuple(map(int, match.groups()))
    crop_bottom = footer_crop_bottom(record.get('footers', []))
    for logo in record['logos'] + record.get('footers', []):
        if logo_in_retained_area(logo, record['bottom'], crop_bottom):
            raise ElabCaptureError("Logo in retained eLabFTW region: " + logo['selector'])
    return record


def install_elab_observer(context, ctx):
    """Read-only per-frame layout monitor, latched across documents."""
    def record(_source, layout):
        if not ctx.elab_observing:
            return
        if not 0 <= layout['bottom'] < 844:
            ctx.elab_layout_errors.append('Invalid navbar bottom')
            return
        match = re.fullmatch(r'rgba?\((\d+),\s*(\d+),\s*(\d+)(?:,\s*1)?\)', layout['color'])
        if not match:
            ctx.elab_layout_errors.append('Navbar background must be opaque RGB')
            return
        color = tuple(map(int, match.groups()))
        if color not in ctx.elab_nav_colors:
            ctx.elab_nav_colors.append(color)
        ctx.elab_crop_top = max(ctx.elab_crop_top, layout['bottom'])
        ctx.elab_measurements.append(layout['bottom'])
        bottom = footer_crop_bottom(layout.get('footers', []))
        ctx.elab_crop_bottom = max(ctx.elab_crop_bottom, bottom)
        ctx.elab_footer_measurements.append(layout.get('footers', []))
        for logo in layout['logos'] + layout.get('footers', []):
            if logo_in_retained_area(logo, layout['bottom'], bottom):
                ctx.elab_layout_errors.append('Logo in retained eLabFTW region: ' + logo['selector'])
    context.expose_binding('__demoElabLayoutRecord', record)
    context.add_init_script("""(() => {
      if (location.origin !== %s) return;
      const inspect = (%s);
      let last = '';
      const check = () => {
        if (document.querySelector('nav#main-navbar')) {
          const layout = inspect();
          const value = JSON.stringify(layout);
          if (last !== value) { last = value; window.__demoElabLayoutRecord(layout); }
        }
      };
      const frame = () => { check(); requestAnimationFrame(frame); };
      requestAnimationFrame(frame);
      addEventListener('pagehide', check);
    })();""" % (json.dumps(FE), LAYOUT_SCRIPT))


def measure_elab(page, ctx):
    record = inspect_elab(page)
    ctx.elab_crop_bottom = max(ctx.elab_crop_bottom, footer_crop_bottom(record.get('footers', [])))
    cropped_height(max(ctx.elab_crop_top, record['bottom']), crop_bottom=ctx.elab_crop_bottom)
    ctx.elab_footer_measurements.append(record.get('footers', []))
    ctx.elab_observing = True
    ctx.elab_crop_top = max(ctx.elab_crop_top, record['bottom'])
    if record['rgb'] not in ctx.elab_nav_colors:
        ctx.elab_nav_colors.append(record['rgb'])
    ctx.elab_measurements.append(record['bottom'])
    return ctx.elab_crop_top


def measure_elab_scroll(page, ctx):
    """Sample both page top and sticky navbar after scroll, then restore position."""
    page.evaluate('document.fonts.ready')
    position = page.evaluate('() => [scrollX, scrollY]')
    for y in (0, 160, 320):
        page.evaluate('(y) => window.scrollTo(0, y)', y)
        page.wait_for_timeout(80)
        measure_elab(page, ctx)
    page.evaluate('p => window.scrollTo(...p)', position)
    page.wait_for_timeout(80)
    measure_elab(page, ctx)


def check_top_band(path, colors, *, video=False):
    """Inspect 2 frames/s (or one PNG), averaging the upper six retained rows."""
    filters = ('fps=2,' if video else '') + 'crop=iw:6:0:0:exact=1,scale=1:1:flags=area,format=rgb24'
    result = subprocess.run(['ffmpeg', '-v', 'error', '-i', str(path), '-vf', filters,
                             '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-'],
                            check=True, capture_output=True)
    data = result.stdout
    if not data or len(data) % 3 or not colors:
        raise ElabCaptureError('Missing cropped top-band evidence')
    for i in range(0, len(data), 3):
        if any(color_near(tuple(data[i:i+3]), color) for color in colors):
            raise ElabCaptureError(f'Navbar-colored top band in {path.name}, sample {i//3}')
    return len(data) // 3


def crop_still(path, crop_top, colors, crop_bottom=0):
    height = cropped_height(crop_top, 2, crop_bottom)
    target = path.with_name(path.stem + '-cropped.png')
    subprocess.run(['ffmpeg', '-y', '-v', 'error', '-i', str(path), '-vf',
                    f'crop=780:{height}:0:{2*crop_top}:exact=1', '-frames:v', '1', str(target)],
                   check=True, capture_output=True)
    check_top_band(target, colors)
    target.replace(path)


def login_cookies(browser, password):
    """The login page and all redirects live in a context without video."""
    context = browser.new_context(locale="en-US", service_workers="block", ignore_https_errors=True)
    try:
        page = context.new_page()
        page.goto(FE + "/login.php", wait_until="domcontentloaded")
        page.locator("input#email").fill("demo@example.org")
        page.locator("input#password").fill(password)
        with page.expect_navigation(wait_until="domcontentloaded"):
            page.get_by_role("button", name="Login", exact=True).click()
        page.goto(FE + "/ucp.php?tab=4", wait_until="domcontentloaded")
        page.locator("#apikeyName").wait_for(state="attached")
        return context.cookies(FE)
    finally:
        context.close()


def verify_elab_fonts(page, crop_top=0, crop_bottom=0):
    page.evaluate("document.fonts.ready")
    for attempt in range(3):
        try:
            return _verify_elab_font_snapshot(page, crop_top, crop_bottom)
        except ElabCaptureError:
            raise
        except Exception as exc:
            if attempt == 2 or "Could not find node with given id" not in str(exc):
                raise


def _verify_elab_font_snapshot(page, crop_top, crop_bottom):
    session = page.context.new_cdp_session(page)
    families = set()
    try:
        session.send("DOM.enable")
        session.send("CSS.enable")
        root = session.send("DOM.getDocument", {"depth": -1, "pierce": True})["root"]
        ids = set(session.send("DOM.querySelectorAll", {
            "nodeId": root["nodeId"], "selector": "*"})["nodeIds"])

        parents = {}

        def extra(node, parent=None):
            if node.get("nodeType") == 1:
                ids.add(node["nodeId"])
            if node.get("pseudoType"):
                parents[node["nodeId"]] = parent
            for key in ("children", "shadowRoots", "pseudoElements"):
                for child in node.get(key, []):
                    extra(child, node["nodeId"])
        extra(root)
        for node_id in ids:
            fonts = session.send("CSS.getPlatformFontsForNode", {"nodeId": node_id})["fonts"]
            used = [f["familyName"] for f in fonts if f["glyphCount"] > 0]
            families.update(used)
            if any('Font Awesome 6 Brands' in f for f in used):
                resolved = session.send("DOM.resolveNode", {"nodeId": parents.get(node_id, node_id)})
                rect = session.send("Runtime.callFunctionOn", {
                    "objectId": resolved["object"]["objectId"], "returnByValue": True,
                    "functionDeclaration": """function() {
                      const r = this.getBoundingClientRect();
                      let visible = r.width > 0 && r.height > 0;
                      for (let p=this; p; p=p.parentElement) {
                        const s=getComputedStyle(p);
                        if (s.display==='none' || s.visibility==='hidden' || Number(s.opacity)===0) visible=false;
                      }
                      return {visible, top:r.top,bottom:r.bottom,left:r.left,right:r.right};
                    }"""})["result"]["value"]
                if logo_in_retained_area(rect, crop_top, crop_bottom):
                    raise ElabCaptureError('Font Awesome 6 Brands in retained eLabFTW region')
        return check_font_families(families)
    finally:
        session.detach()
