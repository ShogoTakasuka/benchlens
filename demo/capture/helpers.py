"""Shared real-UI actions, tap marker, and non-recorded API setup."""
import json
import time
from contextlib import contextmanager
import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

from strings import STRINGS
from ai_timing import VIDEO_FPS, missing_frame_range
from export import normalize_cuts

TAP_SCRIPT = r"""(() => {
  window.__demoTap = (x, y, holdMs = 0) => {
    document.querySelectorAll('[data-demo-tap]').forEach(e => e.remove());
    const dot = document.createElement('div');
    dot.dataset.demoTap = 'true';
    Object.assign(dot.style, {position:'fixed', left:`${x-14}px`, top:`${y-14}px`,
      width:'28px', height:'28px', borderRadius:'50%', background:'rgba(30,120,220,.32)',
      pointerEvents:'none', zIndex:'2147483647'});
    document.documentElement.appendChild(dot);
    setTimeout(() => dot.remove(), 300 + holdMs);
  };
  document.addEventListener('pointerdown', e => {
    window.__demoTap(e.clientX,e.clientY);
  }, true);
})();"""


class AiButtonsError(RuntimeError):
    """Only fixed UI labels are included; safe to print on capture failure."""


def install_ai_guard(context, url_noai):
    state = {"checked": False, "missing": False, "labels": [], "intervals": {}}

    def record(_source, result):
        # The document-side checker excludes noai before publishing. Do not
        # re-read page.url here: a pagehide record can arrive after navigation.
        state["intervals"][result["document"]] = result["intervals"]
        state["checked"] |= result["checked"]
        state["missing"] |= result["missing"]
        if result["missing"]:
            state["labels"] = result["labels"]

    context.expose_binding("__demoAiRecord", record)
    here = Path(__file__).resolve().parent
    context.add_init_script((here / "ai_buttons.js").read_text() + "\n" +
                            (here / "ai_observer.js").read_text().replace(
                                "__NOAI_URL__", json.dumps(url_noai)))
    return state


def check_ai_pages(context, url_noai, state):
    from elab import is_elab_url
    for page in context.pages:
        if is_elab_url(page.url) or page.url.startswith(url_noai):
            continue
        result = page.evaluate("() => window.__demoCheckAiButtons ? "
                               "window.__demoCheckAiButtons(true) : null")
        if result:
            state["intervals"][result["document"]] = result["intervals"]
            state["checked"] |= result["checked"]
            state["missing"] |= result["missing"]
            if result["missing"]:
                state["labels"] = result["labels"]
    if state["missing"]:
        raise AiButtonsError("Missing AI buttons: " + ", ".join(state["labels"]))


def tap(page, locator, hold_ms=0):
    locator.wait_for(state="visible")
    locator.scroll_into_view_if_needed()
    box = locator.bounding_box()
    if box is None:
        raise RuntimeError("Tap target has no visible box")
    x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    page.mouse.move(x, y)
    page.evaluate("([x,y,hold]) => window.__demoTap(x,y,hold)", [x, y, hold_ms])
    page.wait_for_timeout(100 + hold_ms)
    locator.click()
    page.wait_for_timeout(200)


def scroll_scene(page, locator, top=64, *, settle_ms=300):
    """Scroll the page clear of fixed controls; settle_ms=0 needs a later scene wait."""
    target = locator.evaluate("(node, top) => Math.max(0, window.scrollY + node.getBoundingClientRect().top - top)", top)
    # Finish downward so App.jsx's own mobile bar auto-hide settles consistently
    # even when returning from controls further down the page.
    page.evaluate("y => window.scrollTo(0, Math.max(0, y - 16))", target)
    page.wait_for_timeout(50)
    page.evaluate("y => window.scrollTo(0, y)", target)
    # App.jsx animates the mobile bar for 250ms after a scroll.
    if settle_ms:
        page.wait_for_timeout(settle_ms)


class FixedOverlapError(AssertionError):
    pass


def assert_clear_of_fixed(page):
    """Check rendered text/control rects, clipped by viewport and scroll parents.

    App.jsx: .app-container > div (fixed) contains the Addons button and
    LanguageToggle's inline wrapper. Check that fixed rectangle (including
    padding/gaps); header backgrounds have no text and are not candidates.
    Measure each direct text node with Range, including mixed-content labels.
    Controls retain their element boxes, including their padding.
    """
    from elab import is_elab_url
    if is_elab_url(page.url):
        return
    # Call after the scene's existing presentation wait; shot() settles once for PNG.
    result = page.evaluate(r"""() => {
      const intersect = (a, b) => ({left: Math.max(a.left,b.left), top: Math.max(a.top,b.top),
        right: Math.min(a.right,b.right), bottom: Math.min(a.bottom,b.bottom)});
      const positive = r => r && r.right > r.left && r.bottom > r.top;
      const visibleRect = (el, rect = el.getBoundingClientRect(), clipSelf = false) => {
        let r = intersect(rect,
          {left:0, top:0, right:innerWidth, bottom:innerHeight});
        for (let p = el; p; p = p.parentElement) {
          const s = getComputedStyle(p);
          if (s.display === 'none' || s.visibility === 'hidden' || Number(s.opacity) === 0) return null;
          if (p !== el || clipSelf) {
            const b = p.getBoundingClientRect();
            if (/(auto|scroll|hidden|clip)/.test(s.overflowX)) {
              r.left = Math.max(r.left,b.left+p.clientLeft);
              r.right = Math.min(r.right,b.left+p.clientLeft+p.clientWidth);
            }
            if (/(auto|scroll|hidden|clip)/.test(s.overflowY)) {
              r.top = Math.max(r.top,b.top+p.clientTop);
              r.bottom = Math.min(r.bottom,b.top+p.clientTop+p.clientHeight);
            }
          }
        }
        return positive(r) ? r : null;
      };
      const clusters = [...document.querySelectorAll('.app-container > div')].filter(el =>
        getComputedStyle(el).position === 'fixed' &&
        [...el.querySelectorAll('button')].some(b => b.textContent.trim() === 'EN') &&
        [...el.querySelectorAll('button')].some(b => b.textContent.trim() === '日本語'));
      if (clusters.length !== 1) throw new Error('Fixed controls DOM changed');
      const fixed = [...clusters, ...document.querySelectorAll("[data-demo-subtitle]")]
        .map(el => visibleRect(el)).filter(positive);
      const overlaps = [];
      for (const el of document.querySelectorAll('body *')) {
        if (clusters.some(c => c.contains(el)) || el.matches('script,style,option')) continue;
        const textNodes = [...el.childNodes].filter(n => n.nodeType === Node.TEXT_NODE);
        const control = el.matches('button,input,textarea,select,a');
        let text = (control ? el.textContent : textNodes.map(n => n.textContent).join(''))
          .replace(/\s+/g,' ').trim();
        if (el.matches('select')) text = el.selectedOptions[0]?.textContent.trim() || '';
        if (el.matches('input,textarea')) {
          // Never put even demo credentials into an exception.
          text = el.type === 'password' ? (el.value ? '[password]' : '') : (el.value || el.placeholder);
        }
        if (!text) continue;
        const rects = control ? [visibleRect(el)] : textNodes
          .filter(n => n.textContent.trim())
          .flatMap(n => {
            const range = document.createRange();
            range.selectNodeContents(n);
            return [...range.getClientRects()].map(r => visibleRect(el, r, true));
          });
        if (rects.some(r => positive(r) && fixed.some(f => positive(intersect(r,f))))) {
          overlaps.push(text.slice(0,20));
        }
      }
      return {overlaps};
    }""")
    if result["overlaps"]:
        raise FixedOverlapError(f"Fixed controls overlap: {result['overlaps'][0]}")


@dataclass
class CaptureContext:
    url: str
    elab_url: str
    password: str
    api_key: str
    lang: str
    shot_path: Path | None = None
    shot_taken: bool = field(default=False, init=False)
    shot_fonts: list = field(default_factory=list, init=False)

    used_photos: list = field(default_factory=list, init=False)
    expected_model: str = "gemma3:12b"
    ai_model: str | None = None
    url_noai: str | None = None

    def note_photo(self, name):
        """Resolve a logical notebook page for this take's language."""
        return name + 'J' if self.lang == 'ja' and name == 'P1' else name

    def photo(self, name):
        """Return a verified real JPEG or a clearly tracked placeholder path."""
        if not re.fullmatch(r"(?:P1J?|P[3-7])", name):
            raise ValueError("Expected P1, P1J or P3–P7")
        from photo_import import validated_clean
        from notes import load_notes
        root = Path('/photos')
        _, notes_preview = load_notes(self.lang)
        clean = validated_clean(root, (name,))
        # Notebook pages must use the same language and set as seed/transcription.
        source = 'real' if f'{name}.jpg' in clean and not (notes_preview and name in ('P1', 'P1J')) else 'placeholder'
        path = (root if source == 'real' else Path('/placeholders')) / f'{name}.jpg'
        if not path.is_file():
            raise FileNotFoundError(f"Missing {name}; run demo/make-placeholders.sh")
        item = {"name": name, "source": source}
        if item not in self.used_photos:
            self.used_photos.append(item)
        return path

    static_shots: dict = field(default_factory=dict, init=False)
    static_only: bool = False
    no_still: bool = False
    video_started: float | None = None
    page_created_epoch: float | None = None
    page_created_latest_epoch: float | None = None
    cuts: list = field(default_factory=list, init=False)
    allow_wait_subtitle_overlap: bool = False

    def use_ai(self):
        self.ai_model = self.expected_model

    @property
    def ai_mark(self):
        return f"· Ollama ({self.expected_model})"

    elab_font_families: list = field(default_factory=list, init=False)
    elab_shots: list = field(default_factory=list, init=False)
    elab_observing: bool = False
    elab_crop_top: int = 0
    elab_crop_bottom: int = 0
    elab_footer_measurements: list = field(default_factory=list, init=False)
    elab_nav_colors: list = field(default_factory=list, init=False)
    elab_measurements: list = field(default_factory=list, init=False)
    elab_layout_errors: list = field(default_factory=list, init=False)

    def subtitle(self, page, text, ja_text=None, ms=1600, *, persistent=False, allow_overlap=False):
        from elab import is_elab_url
        if ja_text is not None:
            text = text if self.lang == "en" else ja_text
        allow_overlap = allow_overlap or is_elab_url(page.url)
        # Other scripts and persistent captions still require a clear strip.
        page.evaluate("""([text, persistent, allowOverlap, ms]) => {
          document.querySelectorAll('[data-demo-subtitle]').forEach(e => e.remove());
          const el = document.createElement('div');
          el.dataset.demoSubtitle = 'true'; el.textContent = text;
          Object.assign(el.style, {position:'fixed', left:'50%', bottom:'12px',
            transform:'translateX(-50%)', whiteSpace:'nowrap', fontSize:'12px',
            fontFamily:'"Noto Sans", "Noto Sans CJK JP", sans-serif',
            padding:'4px 8px', borderRadius:'4px', color:'#fff',
            background:'rgba(0,0,0,.72)', pointerEvents:'none', zIndex:'2147483646'});
          document.documentElement.appendChild(el);
          const occupied = [];
          const clip = (node, rect) => {
            let r = {left:Math.max(0, rect.left), right:Math.min(innerWidth,rect.right),
              top:Math.max(0,rect.top), bottom:Math.min(innerHeight,rect.bottom)};
            for (let p=node; p; p=p.parentElement) {
              const style = getComputedStyle(p);
              if (style.display==='none' || style.visibility==='hidden' || Number(style.opacity)===0) return null;
              const b = p.getBoundingClientRect();
              if (/(auto|scroll|hidden|clip)/.test(style.overflowY)) {
                r.top=Math.max(r.top,b.top); r.bottom=Math.min(r.bottom,b.bottom);
              }
              if (/(auto|scroll|hidden|clip)/.test(style.overflowX)) {
                r.left=Math.max(r.left,b.left); r.right=Math.min(r.right,b.right);
              }
            }
            return r.right>r.left && r.bottom>r.top ? r : null;
          };
          for (const node of document.querySelectorAll('body *')) {
            if (node.matches('button,input,textarea,select,img')) {
              const r=clip(node,node.getBoundingClientRect()); if (r) occupied.push(r);
            }
            for (const text of node.childNodes) if (text.nodeType===Node.TEXT_NODE && text.textContent.trim()) {
              const range=document.createRange(); range.selectNodeContents(text);
              for (const rect of range.getClientRects()) {
                const r=clip(node,rect); if (r) occupied.push(r);
              }
            }
          }
          const fixed = allowOverlap ? [...document.querySelectorAll('.app-container > div')]
            .filter(node => getComputedStyle(node).position === 'fixed' &&
              [...node.querySelectorAll('button')].some(b => b.textContent.trim() === 'EN') &&
              [...node.querySelectorAll('button')].some(b => b.textContent.trim() === '日本語'))
            .map(node => clip(node,node.getBoundingClientRect())).filter(Boolean) : [];
          const intersects = (a,b) => a.left<b.right && a.right>b.left && a.top<b.bottom && a.bottom>b.top;
          // Union area: text inside a control must not count the same pixels twice.
          const overlapArea = b => {
            const rects = occupied.filter(r => intersects(r,b)).map(r => ({
              left:Math.max(r.left,b.left), right:Math.min(r.right,b.right),
              top:Math.max(r.top,b.top), bottom:Math.min(r.bottom,b.bottom)}));
            const xs = [...new Set(rects.flatMap(r => [r.left,r.right]))].sort((a,b) => a-b);
            let area=0;
            for (let i=1; i<xs.length; i++) {
              const intervals = rects.filter(r => r.left<xs[i] && r.right>xs[i-1])
                .sort((a,b) => a.top-b.top);
              let end=-Infinity, height=0;
              for (const r of intervals) {
                height+=Math.max(0,r.bottom-Math.max(end,r.top));
                end=Math.max(end,r.bottom);
              }
              area+=(xs[i]-xs[i-1])*height;
            }
            return area;
          };
          let placed=false, bestBottom=null, bestArea=Infinity;
          for (let bottom=12; bottom<=220; bottom+=4) {
            el.style.bottom=bottom+'px';
            const b=el.getBoundingClientRect();
            if (allowOverlap) {
              if (b.top<Math.max(0,innerHeight-220) || b.bottom>innerHeight ||
                  b.left<0 || b.right>innerWidth || fixed.some(r => intersects(r,b))) continue;
              const area=overlapArea(b);
              if (area<bestArea) { bestArea=area; bestBottom=bottom; }
            }
            if (!occupied.some(r => r.left<b.right+3 && r.right>b.left-3 && r.top<b.bottom+3 && r.bottom>b.top-3)) {
              placed=true; break;
            }
          }
          if (!placed && bestBottom!==null) { el.style.bottom=bestBottom+'px'; placed=true; }
          if (!placed) { el.remove(); throw new Error('No clear lower subtitle position'); }
          if (!persistent) setTimeout(() => el.remove(), ms);
        }""", [text, persistent, allow_overlap and not persistent, ms])

    def wait_ai_buttons(self, page):
        """Cut the source-frame range that can contain missing AI buttons."""
        if self.url_noai and page.url.startswith(self.url_noai):
            return
        if self.page_created_epoch is None:
            raise RuntimeError("Page clock has not started")
        evidence = page.wait_for_function("""() => {
          const result = window.__demoCheckAiButtons?.();
          return result?.ready ? result.intervals : false;
        }""").json_value()
        if self.static_only:
            return
        for interval in evidence:
            start, end = missing_frame_range(interval, self.page_created_epoch,
                                             self.page_created_latest_epoch)
            self.add_cut(start / VIDEO_FPS, end / VIDEO_FPS)

    def add_cut(self, start, end):
        """Normalize after either AI-button or omitted-wait cuts are added."""
        self.cuts[:] = normalize_cuts([*self.cuts, (start, end)])

    @contextmanager
    def wait_omitted(self, page):
        if self.video_started is None:
            raise RuntimeError("Video clock has not started")
        start = time.monotonic() - self.video_started
        yield
        end = time.monotonic() - self.video_started
        waited = end - start
        if waited > 3:
            n = round(waited)
            self.add_cut(start + 1.0, end - 0.1)
            self.subtitle(page, f"(Waiting time omitted: {n} s)" if self.lang == "en"
                          else f"(待ち時間 {n} 秒を省略)",
                          allow_overlap=self.allow_wait_subtitle_overlap)
            page.wait_for_timeout(1600)
            if self.allow_wait_subtitle_overlap:
                # OCR scene checks and PNG capture must see no transient caption.
                page.locator('[data-demo-subtitle]').wait_for(state="detached")

    @contextmanager
    def slow_network(self, page, *, latency=150, download=65_536, upload=65_536):
        """Throughput is bytes/s; restore unrestricted network on exit."""
        session = page.context.new_cdp_session(page)
        session.send("Network.enable")
        session.send("Network.emulateNetworkConditions", {
            "offline": False, "latency": latency,
            "downloadThroughput": download, "uploadThroughput": upload})
        try:
            self.subtitle(page, "(Recorded on a slowed network)" if self.lang == "en"
                          else "(通信を遅くして撮影)", persistent=True)
            yield
        finally:
            session.send("Network.emulateNetworkConditions", {
                "offline": False, "latency": 0,
                "downloadThroughput": -1, "uploadThroughput": -1})
            session.detach()
            page.locator('[data-demo-subtitle]').evaluate_all("nodes => nodes.forEach(n => n.remove())")


    def shot(self, page, name=None):
        """Capture a 2x scene; named PNGs also support post-video evidence."""
        if self.no_still:
            raise RuntimeError("NO_STILL script cannot create PNGs")
        if name is not None:
            if not re.fullmatch(r"[a-z][a-z0-9-]*", name):
                raise ValueError("Named shots require a simple name")
            if name in self.static_shots:
                raise RuntimeError("Duplicate named shot")
        if name is None and self.shot_taken:
            raise RuntimeError("Only one ctx.shot(page) is allowed per take")
        if self.shot_path is None or page.evaluate("window.devicePixelRatio") != 2:
            raise RuntimeError("PNG requires a target path and device_scale_factor=2")
        from fonts_check import verify_noto_fonts
        page.wait_for_timeout(350)  # Let the tap marker and bar animation expire.
        assert_clear_of_fixed(page)
        from elab import is_elab_url, measure_elab, verify_elab_fonts
        if is_elab_url(page.url):
            measure_elab(page, self)
            self.elab_font_families = sorted(set(self.elab_font_families) | set(verify_elab_fonts(page, self.elab_crop_top, self.elab_crop_bottom)))
        else:
            self.shot_fonts = sorted(set(self.shot_fonts) | set(verify_noto_fonts(page)))
        path = self.shot_path if name is None else self.shot_path.parent / f"{self.shot_path.parent.name}-{name}.png"
        page.screenshot(path=str(path), full_page=False, scale="device")
        if is_elab_url(page.url):
            self.elab_shots.append(path)
        if name is None:
            self.shot_taken = True
        else:
            self.static_shots[name] = path

    @property
    def text(self):
        from notes import load_notes, text_for
        notes, _ = load_notes(self.lang)
        return text_for(self.lang, notes)

    def type(self, page, locator, key, index=None):
        value = self.text[key]
        if index is not None:
            value = value[index]
        if not isinstance(value, str):
            raise ValueError("Choose one allowlisted string")
        tap(page, locator)
        locator.press_sequentially(value, delay=45)

    def secret(self, page, locator, key):
        if locator.get_attribute("type") != "password":
            raise RuntimeError("Unmasked credential input; app must not be changed")
        value = {"password": self.password, "api_key": self.api_key}[key]
        tap(page, locator)
        locator.press_sequentially(value, delay=35)


class DemoApiError(RuntimeError):
    """Only fixed diagnostics, HTTP statuses and machine-readable error codes."""


def demo_api(request, method, origin, path, data=None):
    kwargs = {"data": data} if data is not None else {}
    response = getattr(request, method)(origin + path, **kwargs)
    if not response.ok:
        code = None
        try:
            payload = response.json()
            detail = payload.get("detail") if isinstance(payload, dict) else None
            code = detail.get("code") if isinstance(detail, dict) else None
        except ValueError:
            pass
        suffix = f" ({code})" if isinstance(code, str) and re.fullmatch(r"[a-z_]+", code) else ""
        raise DemoApiError(f"Demo setup {method.upper()} {path}: HTTP {response.status}{suffix}")
    return response.json()


def setup_accounts(admin_api, ctx, origin, *, ordinary_status=None):
    """On a reset database, register the admin first and optionally a user."""
    if not 12 <= len(ctx.password) <= 100 or len(ctx.password.encode()) > 72:
        raise DemoApiError("Demo app password must satisfy the 12–100 character / 72-byte policy.")
    text = STRINGS[ctx.lang]
    admin = {"username": text["admin_username"], "password": ctx.password}
    result = demo_api(admin_api, "post", origin, "/api/auth/register", admin)
    if result["status"] != "active":
        raise DemoApiError("First registration did not become active. Reset the demo app data.")
    result = demo_api(admin_api, "post", origin, "/api/auth/login", admin)
    if result["role"] != "admin" or result["status"] != "active":
        raise DemoApiError("First demo account is not an active administrator. Reset the demo app data.")
    if ordinary_status is None:
        return
    credentials = {"username": text["username"], "password": ctx.password}
    result = demo_api(admin_api, "post", origin, "/api/auth/register", credentials)
    if result["status"] != "pending":
        raise DemoApiError("Second registration did not require approval. Check the app defaults.")
    if ordinary_status == "pending":
        return
    users = demo_api(admin_api, "get", origin, "/api/admin/users")["users"]
    pending = [u for u in users if u["username"] == text["username"]
               and u["role"] == "user" and u["status"] == "pending"]
    if len(pending) != 1:
        raise DemoApiError("Expected one pending ordinary demo user.")
    approved = demo_api(admin_api, "post", origin, f"/api/admin/users/{pending[0]['id']}/approve")
    if approved["role"] != "user" or approved["status"] != "active":
        raise DemoApiError("Administrator approval did not activate the ordinary demo user.")


def setup_session(browser_context, ctx, *, url=None, connect=True, admin=False):
    """Use the filmed BrowserContext's cookies only for the intended account."""
    origin = url or ctx.url
    text = STRINGS[ctx.lang]

    def post(path, data=None):
        return demo_api(browser_context.request, "post", origin, path, data)

    role = "admin" if admin else "user"
    username = text["admin_username"] if admin else text["username"]
    user = post("/api/auth/login", {"username": username, "password": ctx.password})
    if user["role"] != role or user["status"] != "active":
        raise DemoApiError(f"Expected an active {role} for the filmed session.")
    if admin:
        return
    profile = post("/api/profiles", {"name": text["profile"],
                                    "server_url": ctx.elab_url, "api_key": ctx.api_key})
    if connect:
        post(f"/api/profiles/{profile['id']}/connect")


def demo_origin(url, expected):
    parsed = urlparse(url)
    if parsed.scheme != ("https" if expected == "elabftw-demo:8080" else "http") or parsed.netloc != expected or (parsed.path not in ("", "/") or parsed.query or parsed.fragment):
        raise ValueError("Only demo service origins are allowed")
    return url.rstrip("/")


def choose(page, locator, *, label=None, value=None):
    """Tap marker on native select; choose an existing option, never type prose."""
    tap(page, locator)
    if label is not None:
        locator.select_option(label=label)
    else:
        locator.select_option(value=value)
    locator.press("Escape")
    page.wait_for_timeout(350)


def open_addons(page, lang):
    tap(page, page.get_by_title("Addons" if lang == "en" else "アドオン", exact=True))
    page.get_by_role("heading", name="Addons" if lang == "en" else "アドオン", exact=True).wait_for()
    # All takes use the AI-enabled deployment. AddonsPage fetches status on
    # mount; wait for its cards before measuring any scene's scroll position.
    for ident in ("ai-qa", "ocr", "compare"):
        page.get_by_text(f"id: {ident}", exact=True).wait_for()
