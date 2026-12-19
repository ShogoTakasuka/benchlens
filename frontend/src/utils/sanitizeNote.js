/**
 * Sanitise note HTML before the app renders it.
 *
 * The experiment body comes from whatever eLabFTW server a profile points at,
 * so it is untrusted input: a compromised or attacker-run server (or a body
 * that got past the server's own purifier) can carry <script>, event-handler
 * attributes, javascript: URLs or <iframe srcdoc>, which would run as this app
 * and reach every profile of the user through the proxy. DOMPurify removes
 * those while keeping what TinyMCE produces: headings, lists, tables,
 * accordions (<details>/<summary>), inline styles, images and links.
 *
 * Only the DISPLAYED HTML passes through here. The raw body that is written
 * back to eLabFTW is never sanitised, so a note is saved exactly as it was
 * read, plus the user's own insertions. BodyPlacer therefore sanitises each
 * block as it renders it rather than the whole body up front: its insertion
 * paths are block indices that must stay identical between the displayed and
 * the raw body, and a removed element would shift them.
 */
import DOMPurify from 'dompurify';

var CONFIG = {
    // HTML only: inline SVG and MathML are not note content.
    USE_PROFILES: { html: true },
    // TinyMCE accordions. Listed explicitly so the dependency is visible.
    ADD_TAGS: ['details', 'summary'],
    ADD_ATTR: ['open'],
    // No stylesheets and no form controls inside a note: a <style> rule can
    // reach past the note into the app's own controls, and a form could send
    // what the user types to the connected server through the proxy.
    FORBID_TAGS: ['style', 'form', 'input', 'button', 'textarea', 'select', 'option', 'optgroup',
                  'datalist', 'fieldset', 'legend'],
    FORBID_ATTR: ['action', 'formaction']
    // Defaults otherwise: data-* attributes stay (lazy-image markers), data:
    // URLs are allowed on <img> only, and script, event handlers, javascript:
    // URLs, iframe/object/embed go.
};

// Inline styles survive, but only these properties: what TinyMCE and this app
// write for text, tables and images. Positioning, layering, transforms,
// opacity, visibility and anything else that could place note content over
// the app's controls or hide it are not on the list, and a value carrying
// url() is dropped (no image beacons). The browser parses the declaration,
// so CSS escapes, comments and nested tricks are resolved before the check.
var ALLOWED_CSS = {};
[
    'color', 'background-color',
    'font-family', 'font-size', 'font-style', 'font-weight', 'font-variant',
    'line-height', 'letter-spacing', 'word-spacing',
    'text-align', 'text-indent', 'text-transform',
    'text-decoration', 'text-decoration-line', 'text-decoration-style', 'text-decoration-color',
    'text-decoration-thickness',
    'white-space', 'white-space-collapse', 'text-wrap', 'text-wrap-mode', 'text-wrap-style',
    'word-break', 'overflow-wrap', 'vertical-align',
    'width', 'height', 'min-width', 'min-height', 'max-width', 'max-height',
    'display', 'float', 'clear',
    'table-layout', 'border-collapse', 'border-spacing', 'caption-side',
    'list-style-type', 'list-style-position'
].forEach(function (p) { ALLOWED_CSS[p] = true; });
['top', 'right', 'bottom', 'left'].forEach(function (side) {
    ALLOWED_CSS['margin-' + side] = true;
    ALLOWED_CSS['padding-' + side] = true;
    ALLOWED_CSS['border-' + side + '-width'] = true;
    ALLOWED_CSS['border-' + side + '-style'] = true;
    ALLOWED_CSS['border-' + side + '-color'] = true;
});
['top-left', 'top-right', 'bottom-right', 'bottom-left'].forEach(function (corner) {
    ALLOWED_CSS['border-' + corner + '-radius'] = true;
});

// Values that could fetch, compute or hide: no url()/attr()/expression(),
// and no math or variable functions, which could evaluate to a negative or
// unbounded length behind the plain-number check below.
var FORBIDDEN_VALUE = /url\(|expression\(|attr\(|-moz-binding|calc\(|min\(|max\(|clamp\(|var\(|env\(|infinity|nan/i;
// A negative number anywhere in the value (for every property but font-family,
// whose names may legitimately contain a hyphen followed by a digit). Negative
// margins, text-indent or vertical-align would move content out of the note.
var NEGATIVE_NUMBER = /(^|[^\w.-])-\s*\.?\d/;

/** Keep only the allowed declarations of one style attribute value. */
function filterStyle(value) {
    var probe = document.createElement('span');
    probe.setAttribute('style', value);   // detached element: parsed, never rendered or fetched
    var decl = probe.style;
    var kept = [];
    for (var i = 0; i < decl.length; i++) {
        var prop = decl[i];
        if (!ALLOWED_CSS[prop]) continue;
        var v = decl.getPropertyValue(prop);
        if (FORBIDDEN_VALUE.test(v)) continue;
        if (prop !== 'font-family' && NEGATIVE_NUMBER.test(v)) continue;
        kept.push(prop + ': ' + v + (decl.getPropertyPriority(prop) ? ' !important' : ''));
    }
    return kept.join('; ');
}

/**
 * Inline style for the element that holds sanitised note HTML: nothing the
 * note may still style can paint outside that element, whatever its size.
 * Use it on every container that renders sanitizeNoteHtml() output.
 */
export var NOTE_CONTAINER_STYLE = { overflow: 'hidden', contain: 'paint' };

DOMPurify.addHook('uponSanitizeAttribute', function (node, data) {
    if (data.attrName !== 'style') return;
    var filtered = filterStyle(data.attrValue);
    if (filtered) {
        data.attrValue = filtered;
    } else {
        data.keepAttr = false;
    }
});

/** Return `html` with anything that could run script, or cover the app, removed. */
export function sanitizeNoteHtml(html) {
    if (!html) return '';
    return DOMPurify.sanitize(String(html), CONFIG);
}
