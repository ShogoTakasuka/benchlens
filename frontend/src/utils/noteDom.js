/**
 * Note-body DOM helpers shared by BodyPlacer and the addons that write into an
 * experiment body (Ask AI, OCR, Compare).
 *
 * The body is addressed by *structure*, never by text offsets:
 * - top-level blocks (element / non-blank text nodes directly under <body>)
 * - global table cells (every <td>/<th> in document order)
 * - accordions (every <details> in document order) and the blocks inside them
 *
 * The display HTML (img src rewritten to lazy-loading placeholders) and the raw HTML (real
 * app/download.php sources) are structurally identical, so indices computed on
 * one apply to the other.
 */

export function parseBody(html) {
    return new DOMParser().parseFromString(html || '', 'text/html');
}

/**
 * Collect the top-level "blocks" of a container: element nodes plus any text
 * nodes that carry non-whitespace content. Whitespace-only text nodes
 * (indentation between tags) are skipped.
 */
export function topLevelBlocks(containerEl) {
    var out = [];
    var nodes = containerEl.childNodes;
    for (var i = 0; i < nodes.length; i++) {
        var n = nodes[i];
        if (n.nodeType === 1) {
            out.push(n);
        } else if (n.nodeType === 3 && n.nodeValue && n.nodeValue.trim() !== '') {
            out.push(n);
        }
    }
    return out;
}

/**
 * Accordions are TinyMCE <details> elements (class "mce-accordion" inside the
 * editor, but plain <details> once saved) with a <summary> and a body. Their
 * content is collapsed by default in eLabFTW. Every <details> in the document
 * (in document order) is an addressable container whose body children are
 * placeable blocks.
 */
export function accordionsOf(doc) {
    return Array.prototype.slice.call(doc.body.querySelectorAll('details'));
}

/** The element that holds an accordion's content (fallback: the details itself). */
export function accordionBodyEl(detailsEl) {
    var kids = detailsEl.children;
    for (var i = 0; i < kids.length; i++) {
        var c = kids[i];
        if (c.tagName !== 'SUMMARY' && /\bmce-accordion-body\b/.test(c.className || '')) return c;
    }
    return detailsEl;
}

/** Placeable blocks inside an accordion (excluding its <summary>). */
export function accordionBlocks(detailsEl) {
    var container = accordionBodyEl(detailsEl);
    return topLevelBlocks(container).filter(function (n) {
        return !(n.nodeType === 1 && n.tagName === 'SUMMARY');
    });
}

export function isAccordion(node) {
    return node.nodeType === 1 && node.tagName === 'DETAILS';
}

/**
 * Placeable blocks of ANY container element (body, <details>, table cell,
 * wrapper <div>, ...): its element / non-blank text children, minus an
 * accordion's <summary>. This is the one definition used both for rendering
 * insertion slots and for resolving a path at save time, so display and raw
 * documents (structurally identical) always agree.
 */
export function blocksOf(containerEl) {
    return topLevelBlocks(containerEl).filter(function (n) {
        return !(n.nodeType === 1 && n.tagName === 'SUMMARY');
    });
}

/**
 * A container path: the sequence of block indices to follow from <body>
 * (each index taken in blocksOf() of the previous container). [] is the body
 * itself. Returns the container element, or null when the path no longer
 * matches the document.
 */
export function resolvePath(doc, path) {
    var el = doc.body;
    for (var i = 0; i < (path || []).length; i++) {
        var blocks = blocksOf(el);
        el = blocks[path[i]];
        if (!el || el.nodeType !== 1) return null;
    }
    return el;
}

/**
 * Path of `descendant` relative to `baseEl` (whose own path is `basePath`),
 * following blocksOf() at each level. Used for table cells, whose path runs
 * table > tbody > tr > td.
 */
export function pathOfDescendant(basePath, baseEl, descendant) {
    var chain = [];
    var node = descendant;
    while (node && node !== baseEl) {
        chain.unshift(node);
        node = node.parentNode;
    }
    if (node !== baseEl) return null;
    var path = basePath.slice();
    var parent = baseEl;
    for (var i = 0; i < chain.length; i++) {
        var idx = blocksOf(parent).indexOf(chain[i]);
        if (idx < 0) return null;
        path.push(idx);
        parent = chain[i];
    }
    return path;
}

export function pathKey(path) {
    return (path || []).join('/');
}

export function isTable(node) {
    return node.nodeType === 1 && node.tagName === 'TABLE';
}

/**
 * Find the <img> that displays an upload (by its long_name), or null.
 */
export function findImageByLongName(doc, longName) {
    if (!longName) return null;
    var imgs = doc.querySelectorAll('img');
    for (var i = 0; i < imgs.length; i++) {
        var src = imgs[i].getAttribute('src') || '';
        if (src.indexOf('f=' + longName) >= 0) return imgs[i];
    }
    return null;
}

/**
 * Insert `block` after an image AND everything already attached to it (its
 * caption, and any previously-added Q&A/OCR blocks), so new information about
 * the same image stacks downward instead of being wedged between the image and
 * its existing content.
 *
 * "Attached" siblings are the nodes following the image up to (but not
 * including) the next image or a block that itself contains an image — i.e. the
 * start of another image's group.
 *
 * @param {Element} img - the <img> in the note body
 * @param {Node} block - the element to insert
 */
export function insertAfterImageGroup(img, block) {
    var node = img;
    var next = img.nextSibling;
    while (next) {
        if (next.nodeType === 1) {
            if (next.tagName === 'IMG') break;
            if (next.querySelector && next.querySelector('img')) break;
        }
        node = next;
        next = next.nextSibling;
    }
    if (node.nextSibling) {
        node.parentNode.insertBefore(block, node.nextSibling);
    } else {
        node.parentNode.appendChild(block);
    }
}

/**
 * A placement target, as chosen in BodyPlacer:
 *   { kind: 'path', path, slot }  before block `slot` of the container at
 *                                 `path` (see resolvePath; slot >= count appends)
 *   { kind: 'end' }               appended at the end of the body
 *   { kind: 'image', longName }   after the image group of that upload
 * Legacy kinds still accepted:
 *   { kind: 'slot', slot }        == path [] (top level)
 *   { kind: 'acc',  acc, slot }   before block `slot` inside the acc-th <details>
 *   { kind: 'cell', cell }        appended inside the cell-th <td>/<th>
 *
 * Inserts `nodes` (one node or an array, kept in order) into `doc` at the
 * target. The anchor is resolved ONCE before inserting, so several nodes end up
 * in array order (resolving per node would reverse them, since each inserted
 * node becomes the new block at that index). Returns true when placed, false
 * when the target could not be resolved (caller decides on a fallback).
 */
export function insertAtTarget(doc, target, nodes) {
    if (!target) return false;
    var list = Array.isArray(nodes) ? nodes : [nodes];
    if (list.length === 0) return true;

    function insertAllBefore(parent, anchor) {
        list.forEach(function (n) {
            if (anchor) parent.insertBefore(n, anchor);
            else parent.appendChild(n);
        });
    }

    if (target.kind === 'end') {
        insertAllBefore(doc.body, null);
        return true;
    }
    if (target.kind === 'image') {
        var img = findImageByLongName(doc, target.longName);
        if (!img || !img.parentNode) return false;
        // insertAfterImageGroup appends after the group each time, so order is kept.
        list.forEach(function (n) { insertAfterImageGroup(img, n); });
        return true;
    }
    if (target.kind === 'path') {
        var container = resolvePath(doc, target.path);
        if (!container) return false;
        var cb = blocksOf(container);
        insertAllBefore(container, target.slot < cb.length ? cb[target.slot] : null);
        return true;
    }
    if (target.kind === 'slot') {
        var blocks = topLevelBlocks(doc.body);
        insertAllBefore(doc.body, target.slot < blocks.length ? blocks[target.slot] : null);
        return true;
    }
    if (target.kind === 'acc') {
        var det = accordionsOf(doc)[target.acc];
        if (!det) return false;
        var inner = accordionBlocks(det);
        insertAllBefore(accordionBodyEl(det), target.slot < inner.length ? inner[target.slot] : null);
        return true;
    }
    if (target.kind === 'cell') {
        var cell = doc.body.querySelectorAll('td,th')[target.cell];
        if (!cell) return false;
        insertAllBefore(cell, null);
        return true;
    }
    return false;
}

/**
 * Human-readable label for a target (used in the addons' placement summary).
 */
export function describeTarget(target, lang) {
    var ja = lang === 'ja';
    if (!target) return '';
    if (target.kind === 'end') return ja ? '本文の末尾' : 'End of note';
    if (target.kind === 'image') return ja ? '画像の直下' : 'Below the image';
    if (target.kind === 'path') {
        var depth = (target.path || []).length;
        var where = depth === 0 ? (ja ? '本文' : 'top level') : (ja ? '入れ子(深さ ' + depth + ')' : 'nested, depth ' + depth);
        return ja ? (where + ' の位置 #' + (target.slot + 1)) : (where + ', gap #' + (target.slot + 1));
    }
    if (target.kind === 'slot') return ja ? ('段落の間 #' + (target.slot + 1)) : ('Gap #' + (target.slot + 1));
    if (target.kind === 'acc') return ja ? ('折りたたみ ' + (target.acc + 1) + ' 内 #' + (target.slot + 1)) : ('Section ' + (target.acc + 1) + ', gap #' + (target.slot + 1));
    if (target.kind === 'cell') return ja ? ('表のセル #' + (target.cell + 1)) : ('Table cell #' + (target.cell + 1));
    return '';
}
