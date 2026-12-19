/**
 * BodyPlacer Module
 *
 * Lets the user insert [imageNN] placeholders, or standalone text notes,
 * into an eLabFTW experiment body directly from the mobile app (no need to
 * pre-write them on the desktop editor).
 *
 * The body is treated as a tree of CONTAINERS. A container is any element
 * whose children are placeable blocks: the <body>, an accordion (<details>),
 * a table cell, or any wrapper element that itself holds accordions/tables.
 * Between the blocks of every container (and before the first / after the
 * last) there is an insertion slot, so content can be placed:
 * - between top-level blocks,
 * - inside accordions at any depth (also accordions inside table cells or
 *   inside other wrapper elements),
 * - inside table cells, before / between / after whatever the cell already
 *   holds (an empty cell is one tap target).
 *
 * A target is addressed structurally as { kind: 'path', path, slot }: `path`
 * is the sequence of block indices from <body> to the container (see
 * noteDom.resolvePath), `slot` the index of the block the new node goes in
 * front of (== block count appends). Display and save use two parses of
 * structurally-identical HTML (they differ only in <img src>), so a path
 * computed on the preview resolves to the same place in the raw body.
 *
 * Two insertion modes:
 * - Image mode (default): records an [imageNN] placeholder, replaced by an
 *   uploaded image later (the upload-fill logic also handles placeholders
 *   inside table cells).
 * - Text mode: records a text note with a user-chosen appearance (plain
 *   paragraph / caption style / framed note), written as final HTML on save.
 *   Styles are fixed inline values (NOT var(--color-*)) because the body is
 *   also rendered inside eLabFTW itself.
 *
 * Accordions are shown CLOSED at first (like in eLabFTW); tapping the heading
 * opens one (display only, nothing is written back). Images inside the
 * preview load lazily (see utils/lazyImages.js), so a note with many images
 * is usable before any of them has been downloaded.
 *
 * @module BodyPlacer
 */

import React, { useState, useMemo, useRef } from 'react';
import {
    parseBody, blocksOf, accordionBodyEl, isAccordion, isTable,
    resolvePath, pathOfDescendant, pathKey
} from '../utils/noteDom';
import { sanitizeNoteHtml, NOTE_CONTAINER_STYLE } from '../utils/sanitizeNote';

/** Zero-pad to two digits: 3 -> "03", 12 -> "12". */
function pad2(n) {
    return n < 10 ? '0' + n : '' + n;
}

function placeholderText(n) {
    return '[image' + pad2(n) + ']';
}

/** Highest existing [imageNN] number in the body, or 0 if none. */
function highestExistingNumber(html) {
    var regex = /\[image(\d+)\]/gi;   // (\d+) not 0*(\d+): no ambiguous backtracking on long zero runs
    var max = 0;
    var m;
    while ((m = regex.exec(html || '')) !== null) {
        var v = parseInt(m[1], 10);
        if (v > max) max = v;
    }
    return max;
}

// UI strings, keyed by language (switched by the app-wide EN/JA toggle)
// by passing a `lang` prop from a parent. English is the default.
var STRINGS = {
    en: {
        intro: 'Tap a gap between blocks, or a table cell (before / after what it holds), to insert at that position. Sections are closed at first: tap a heading to open it and insert inside. Switch the mode to insert either an image placeholder (replaced by an uploaded image after saving) or a text note.',
        emptyBody: 'The note is empty. Use the button below to insert at the top.',
        next: 'Next',
        insertHere: 'Insert image here',
        accordionToggle: 'Open / close this section (display only)',
        accordionUntitled: '(untitled section)',
        insertTextHere: 'Insert text here',
        modeImage: 'Image',
        modeText: 'Text',
        editorTitle: 'Insert text',
        editorPlaceholder: 'Enter the text to insert',
        variantPlain: 'Plain paragraph',
        variantCaption: 'Caption (small)',
        variantFramed: 'Framed note',
        add: 'Add',
        cancel: 'Cancel',
        save: 'Save',
        saving: 'Saving...',
        savedCount: function (n) { return 'Save (' + n + ' to insert)'; },
        reset: 'Reset',
        pickIntro: 'Tap a gap between blocks, a table cell, or a gap inside a section (tap its heading to open it) to choose where the result will be inserted.',
        pickHere: 'Insert result here',
        pickedHere: '✓ Result will be inserted here'
    },
    ja: {
        intro: '段落の間や表のセル(中身の前後)をタップすると、その位置に挿入できます。折りたたみは最初は閉じています。見出しをタップして開くと、中にも挿入できます。モード切替で「画像プレースホルダ」(保存後のアップロードで画像に置換)か「テキスト」を選べます。',
        emptyBody: '本文が空です。下のボタンで先頭に挿入できます。',
        next: '次',
        insertHere: 'ここに画像を挿入',
        accordionToggle: 'この折りたたみ部分を開閉(表示のみ)',
        accordionUntitled: '(無題のセクション)',
        insertTextHere: 'ここにテキストを挿入',
        modeImage: '画像',
        modeText: 'テキスト',
        editorTitle: 'テキストを挿入',
        editorPlaceholder: '挿入するテキストを入力',
        variantPlain: '標準の段落',
        variantCaption: 'コメント風（小さめ）',
        variantFramed: '枠付きメモ',
        add: '追加',
        cancel: 'キャンセル',
        save: '保存',
        saving: '保存中...',
        savedCount: function (n) { return '保存 (' + n + '件挿入)'; },
        reset: 'リセット',
        pickIntro: '段落の間、表のセル、折りたたみ内の間(見出しをタップして開く)をタップして、結果を挿入する位置を選んでください。',
        pickHere: 'ここに結果を挿入',
        pickedHere: '✓ ここに結果を挿入します'
    }
};

/**
 * Build the DOM element for one text note. `textContent` assignment makes the
 * browser escape the user text, so no manual HTML escaping is needed.
 * Inline styles are fixed values (not CSS variables) because the note body is
 * also rendered inside eLabFTW itself. `white-space:pre-wrap` preserves the
 * line breaks typed in the editor.
 */
function makeTextElement(doc, text, variant) {
    var el;
    if (variant === 'caption') {
        el = doc.createElement('p');
        el.setAttribute('style', 'font-size:13px;color:#3B4953;white-space:pre-wrap;margin:4px 0;');
    } else if (variant === 'framed') {
        el = doc.createElement('div');
        el.setAttribute('style', 'border-left:3px solid #5A7863;background-color:#F4F9EE;color:#3B4953;padding:8px 10px;margin:6px 0;border-radius:4px;white-space:pre-wrap;');
    } else {
        el = doc.createElement('p');
        el.setAttribute('style', 'white-space:pre-wrap;');
    }
    el.textContent = text;
    return el;
}

/** Does this element hold accordions or tables somewhere inside? */
function holdsStructure(el) {
    return el.nodeType === 1 && !!el.querySelector('details,table');
}

/** The <summary> of a <details>, or null. */
function summaryOf(detailsEl) {
    for (var i = 0; i < detailsEl.children.length; i++) {
        if (detailsEl.children[i].tagName === 'SUMMARY') return detailsEl.children[i];
    }
    return null;
}

/**
 * @param {Object} props
 * @param {string} props.rawBody - Original body HTML (with app/download.php img src).
 * @param {string} props.displayBody - Body HTML with lazy-loading img src (for preview).
 * @param {boolean} props.saving - Whether a save is in progress.
 * @param {Function} props.onSave - Called with the rebuilt raw body HTML string.
 * @param {boolean} [props.pickMode] - Single-target picker: tapping a slot
 *   calls `onPick(target)` instead of recording an insertion; no mode toggle,
 *   editor, chips or save bar are shown. Used by the AI addons to let the user
 *   choose where a generated block goes.
 * @param {Function} [props.onPick] - pickMode callback: ({ kind: 'path', path, slot }).
 * @param {Object} [props.picked] - pickMode: the currently chosen target (highlighted).
 */
function BodyPlacer(props) {
    var rawBody = props.rawBody || '';
    var displayBody = props.displayBody || '';
    var saving = props.saving;
    var onSave = props.onSave;
    var pickMode = !!props.pickMode;
    var onPick = props.onPick || function () {};
    var picked = props.picked || null;
    var t = STRINGS[props.lang] || STRINGS.en;

    function sameTarget(a, b) {
        return !!a && !!b && a.kind === 'path' && b.kind === 'path' && pathKey(a.path) === pathKey(b.path) && a.slot === b.slot;
    }

    // Insertions: { id, type: 'image', target, number } | { id, type: 'text', target, text, variant }
    // where target = { kind: 'path', path, slot }.
    var insertionsState = useState([]);
    var insertions = insertionsState[0];
    var setInsertions = insertionsState[1];

    // Insertion mode: taps record an image placeholder or open the text editor.
    var modeState = useState('image');
    var mode = modeState[0];
    var setMode = modeState[1];

    // Pending text editor target, plus its inputs.
    var editorTargetState = useState(null);
    var editorTarget = editorTargetState[0];
    var setEditorTarget = editorTargetState[1];
    var editorTextState = useState('');
    var editorText = editorTextState[0];
    var setEditorText = editorTextState[1];
    var editorVariantState = useState('plain');
    var editorVariant = editorVariantState[0];
    var setEditorVariant = editorVariantState[1];

    var idRef = useRef(0);

    // Parse the display body once; render straight from its DOM nodes.
    var displayDoc = useMemo(function () {
        return parseBody(displayBody);
    }, [displayBody]);
    var displayBlocks = blocksOf(displayDoc.body);

    // Accordions start closed; the user opens one by tapping its heading.
    // Keyed by the accordion's container path (display only).
    var openState = useState({});
    var openMap = openState[0];
    var setOpenMap = openState[1];

    var existingMax = useMemo(function () {
        return highestExistingNumber(rawBody);
    }, [rawBody]);

    function nextNumber() {
        var used = existingMax;
        insertions.forEach(function (ins) {
            // Text insertions carry no number and must not affect numbering.
            if (ins.type === 'image' && ins.number > used) used = ins.number;
        });
        return used + 1;
    }

    function tapSlot(path, slot) {
        var target = { kind: 'path', path: path, slot: slot };
        if (pickMode) { onPick(target); return; }
        if (mode === 'text') {
            setEditorTarget(target);
            return;
        }
        idRef.current = idRef.current + 1;
        setInsertions(insertions.concat([{ id: idRef.current, type: 'image', target: target, number: nextNumber() }]));
    }

    function confirmText() {
        if (!editorTarget || editorText.trim() === '') return;
        idRef.current = idRef.current + 1;
        setInsertions(insertions.concat([{
            id: idRef.current,
            type: 'text',
            target: editorTarget,
            text: editorText.replace(/\s+$/, ''),
            variant: editorVariant
        }]));
        setEditorTarget(null);
        setEditorText('');
    }

    function cancelText() {
        setEditorTarget(null);
        setEditorText('');
    }

    function removeById(id) {
        setInsertions(insertions.filter(function (ins) { return ins.id !== id; }));
    }

    function resetAll() {
        setInsertions([]);
    }

    function insertionsAt(path, slot) {
        var here = { kind: 'path', path: path, slot: slot };
        return insertions.filter(function (ins) { return sameTarget(ins.target, here); });
    }

    /**
     * Rebuild the raw body HTML with the recorded insertions. Built from a
     * fresh parse of the original raw body so real image sources are kept.
     * Every container and its block list is resolved BEFORE any insertion:
     * inserting into an outer container would otherwise shift the indices
     * that inner paths rely on. Insertions at one slot keep their recorded
     * order because each lands right before the same anchor block.
     */
    function buildNewBody() {
        var doc = parseBody(rawBody);
        var anchors = {};
        insertions.forEach(function (ins) {
            var key = pathKey(ins.target.path);
            if (anchors[key]) return;
            var container = resolvePath(doc, ins.target.path);
            anchors[key] = container ? { container: container, blocks: blocksOf(container) } : null;
        });
        insertions.forEach(function (ins) {
            var a = anchors[pathKey(ins.target.path)];
            if (!a) return;
            var node;
            if (ins.type === 'text') {
                node = makeTextElement(doc, ins.text, ins.variant);
            } else {
                node = doc.createElement('p');
                node.textContent = placeholderText(ins.number);
            }
            var anchor = ins.target.slot < a.blocks.length ? a.blocks[ins.target.slot] : null;
            if (anchor) a.container.insertBefore(node, anchor);
            else a.container.appendChild(node);
        });
        return doc.body.innerHTML;
    }

    function handleSave() {
        if (insertions.length === 0) return;
        onSave(buildNewBody());
    }

    // Chip label: [imageNN] for placeholders, a truncated preview for text notes.
    function chipLabel(ins) {
        if (ins.type === 'text') {
            var s = ins.text.replace(/\s+/g, ' ').trim();
            return '📝 ' + (s.length > 14 ? s.slice(0, 14) + '…' : s);
        }
        return placeholderText(ins.number);
    }

    // A small removable chip for one inserted placeholder or text note.
    function renderChip(ins) {
        return (
            <span
                key={ins.id}
                style={{
                    display: 'inline-flex',
                    alignItems: 'center',
                    gap: '4px',
                    padding: '2px 4px 2px 8px',
                    backgroundColor: ins.type === 'text' ? 'var(--color-dark)' : 'var(--color-primary)',
                    color: ins.type === 'text' ? 'var(--color-white)' : 'white',
                    borderRadius: '12px',
                    fontSize: '12px',
                    fontWeight: 'bold'
                }}
            >
                {chipLabel(ins)}
                <button
                    onClick={function (e) { e.stopPropagation(); removeById(ins.id); }}
                    disabled={saving}
                    style={{
                        width: '18px',
                        height: '18px',
                        borderRadius: '50%',
                        border: 'none',
                        backgroundColor: 'var(--color-danger)',
                        color: 'white',
                        fontSize: '12px',
                        lineHeight: 1,
                        cursor: saving ? 'default' : 'pointer',
                        display: 'flex',
                        alignItems: 'center',
                        justifyContent: 'center'
                    }}
                    title="Remove"
                >
                    ×
                </button>
            </span>
        );
    }

    // Label for a gap button: pick mode shows a single "insert result here" /
    // "✓ chosen" state; edit mode follows the image/text mode.
    function gapLabel(pickedHere) {
        if (pickMode) return pickedHere ? t.pickedHere : ('＋ ' + t.pickHere);
        return '＋ ' + (mode === 'text' ? t.insertTextHere : t.insertHere);
    }

    /**
     * One insertion slot of a container. `compact` (inside table cells) draws
     * a thin bar with just "＋" so image-grid tables stay readable.
     */
    function renderSlot(path, slot, compact) {
        var here = insertionsAt(path, slot);
        var target = { kind: 'path', path: path, slot: slot };
        var pendingHere = sameTarget(editorTarget, target) || (pickMode && sameTarget(picked, target));
        return (
            <div key={'slot-' + pathKey(path) + '-' + slot} style={{ margin: compact ? '2px 0' : '4px 0' }}>
                <button
                    onClick={function (e) { e.stopPropagation(); tapSlot(path, slot); }}
                    disabled={saving}
                    style={{
                        width: '100%',
                        padding: compact ? '2px' : '6px',
                        border: pendingHere ? '2px solid var(--color-primary)' : '1px dashed var(--color-light)',
                        borderRadius: '6px',
                        backgroundColor: pendingHere ? 'var(--color-chip)' : 'var(--color-panel2)',
                        color: 'var(--color-primary)',
                        fontSize: compact ? '11px' : '12px',
                        fontWeight: '600',
                        lineHeight: 1.2,
                        cursor: saving ? 'default' : 'pointer'
                    }}
                    title={pickMode ? t.pickHere : (mode === 'text' ? t.insertTextHere : t.insertHere)}
                >
                    {compact ? (pendingHere ? '✓' : '＋') : gapLabel(pendingHere)}
                </button>
                {here.length > 0 && (
                    <div style={{ display: 'flex', flexWrap: 'wrap', gap: '6px', marginTop: '4px' }}>
                        {here.map(renderChip)}
                    </div>
                )}
            </div>
        );
    }

    /**
     * A container: its blocks with an insertion slot before, between and
     * after them. `path` addresses the container itself.
     */
    function renderContainer(el, path, compact) {
        var blocks = blocksOf(el);
        var out = [renderSlot(path, 0, compact)];
        blocks.forEach(function (block, i) {
            out.push(renderBlock(block, path.concat([i]), compact));
            out.push(renderSlot(path, i + 1, compact));
        });
        return out;
    }

    /**
     * An accordion (<details>): heading as an open/close toggle (closed at
     * first), body rendered as a container when open, so blocks can be placed
     * inside it. Nested accordions / tables inside are handled by
     * renderBlock, at any depth.
     */
    function renderAccordion(detailsNode, path, compact) {
        var key = pathKey(path);
        var isOpen = !!openMap[key];
        var summaryNode = summaryOf(detailsNode);
        var bodyEl = accordionBodyEl(detailsNode);
        // A dedicated body <div> is itself a block of the <details>; the
        // container path must go through it.
        var bodyPath = bodyEl === detailsNode ? path : path.concat([blocksOf(detailsNode).indexOf(bodyEl)]);
        return (
            <div key={'acc-' + key} style={{ border: '1px solid var(--color-light)', borderRadius: '8px', backgroundColor: 'var(--color-white)', margin: '4px 0' }}>
                <button
                    onClick={function (e) {
                        e.stopPropagation();
                        var next = {}; for (var k in openMap) next[k] = openMap[k];
                        next[key] = !isOpen; setOpenMap(next);
                    }}
                    style={{ width: '100%', textAlign: 'left', padding: '8px 10px', border: 'none', background: 'var(--color-panel2)', color: 'var(--color-dark)', fontWeight: '600', fontSize: '13px', borderRadius: isOpen ? '8px 8px 0 0' : '8px', cursor: 'pointer' }}
                    title={t.accordionToggle}
                >
                    {isOpen ? '▾ ' : '▸ '}
                    <span
                        style={{ display: 'inline-block', maxWidth: '100%', verticalAlign: 'bottom', overflow: NOTE_CONTAINER_STYLE.overflow, contain: NOTE_CONTAINER_STYLE.contain }}
                        dangerouslySetInnerHTML={{ __html: summaryNode ? sanitizeNoteHtml(summaryNode.innerHTML) : t.accordionUntitled }}
                    />
                </button>
                {isOpen && <div style={{ padding: '6px 8px' }}>{renderContainer(bodyEl, bodyPath, compact)}</div>}
            </div>
        );
    }

    // One table cell: an empty cell is a single tap target; a cell with
    // content is a container with compact slots before / between / after its
    // blocks (accordions or nested tables inside are live, too).
    function renderCell(cellNode, path, key) {
        var blocks = blocksOf(cellNode);
        var colSpan = parseInt(cellNode.getAttribute('colspan'), 10) || undefined;
        var rowSpan = parseInt(cellNode.getAttribute('rowspan'), 10) || undefined;
        var first = { kind: 'path', path: path, slot: 0 };
        var here = insertionsAt(path, 0);
        var pendingHere = sameTarget(editorTarget, first) || (pickMode && sameTarget(picked, first));
        if (blocks.length === 0) {
            return (
                <td
                    key={key}
                    colSpan={colSpan}
                    rowSpan={rowSpan}
                    onClick={function () { if (!saving) tapSlot(path, 0); }}
                    style={{
                        border: pendingHere ? '2px solid var(--color-primary)' : '1px solid #C9D6BF',
                        padding: '4px',
                        verticalAlign: 'top',
                        minWidth: '48px',
                        height: '44px',
                        backgroundColor: (pendingHere || here.length > 0) ? 'var(--color-chip)' : 'var(--color-panel2)',
                        cursor: saving ? 'default' : 'pointer'
                    }}
                    title={pickMode ? t.pickHere : (mode === 'text' ? t.insertTextHere : t.insertHere)}
                >
                    {here.length > 0 ? (
                        <div style={{ display: 'flex', flexWrap: 'wrap', gap: '4px' }}>{here.map(renderChip)}</div>
                    ) : (
                        <div style={{ color: pendingHere ? 'var(--color-primary)' : 'var(--color-light)', fontSize: '18px', textAlign: 'center', fontWeight: '600', lineHeight: 1 }}>
                            {pickMode && pendingHere ? '✓' : '＋'}
                        </div>
                    )}
                </td>
            );
        }
        return (
            <td
                key={key}
                colSpan={colSpan}
                rowSpan={rowSpan}
                style={{ border: '1px solid #C9D6BF', padding: '4px', verticalAlign: 'top', minWidth: '48px', backgroundColor: '#fff' }}
            >
                {renderContainer(cellNode, path, true)}
            </td>
        );
    }

    // A table: every cell is a container. Cell paths run table > tbody > tr > td.
    function renderTable(tableNode, path) {
        var rows = Array.prototype.slice.call(tableNode.querySelectorAll('tr')).filter(function (tr) {
            // Only rows of THIS table (nested tables are rendered by their own cell).
            return tr.closest('table') === tableNode;
        });
        return (
            <div key={'table-' + pathKey(path)} style={{ overflowX: 'auto', margin: '4px 0' }}>
                <table style={{ borderCollapse: 'collapse', width: '100%' }}>
                    <tbody>
                        {rows.map(function (tr, ri) {
                            var cellNodes = Array.prototype.slice.call(tr.children).filter(function (c) {
                                return c.tagName === 'TD' || c.tagName === 'TH';
                            });
                            return (
                                <tr key={'r-' + ri}>
                                    {cellNodes.map(function (cell, ci) {
                                        var cellPath = pathOfDescendant(path, tableNode, cell);
                                        return renderCell(cell, cellPath || path, 'c-' + ri + '-' + ci);
                                    })}
                                </tr>
                            );
                        })}
                    </tbody>
                </table>
            </div>
        );
    }

    // A wrapper element that holds accordions/tables somewhere inside: shown
    // as a light frame whose children are rendered live (a container), so the
    // structures inside stay reachable.
    function renderWrapper(el, path, compact) {
        return (
            <div key={'wrap-' + pathKey(path)} style={{ border: '1px dashed #E0E8D8', borderRadius: '6px', padding: '4px 6px', margin: '4px 0' }}>
                {renderContainer(el, path, compact)}
            </div>
        );
    }

    // A read-only block (no structure inside): rendered as its own HTML. The
    // block is sanitised here, per block, rather than the whole body up front:
    // the paths above are block indices shared with the raw body, and dropping
    // a dangerous element from the display copy would shift them.
    function renderOpaque(block, path) {
        if (block.nodeType === 3) {
            return (
                <div key={'text-' + pathKey(path)} style={{ padding: '4px 6px', color: 'var(--color-dark)', fontSize: '13px' }}>
                    {block.nodeValue}
                </div>
            );
        }
        return (
            <div
                key={'block-' + pathKey(path)}
                className="note-content-body"
                style={{
                    padding: '6px',
                    borderRadius: '6px',
                    backgroundColor: '#ffffff',
                    border: '1px solid #E0E8D8',
                    fontSize: '13px',
                    color: '#3B4953',
                    pointerEvents: 'none',
                    // Clip: note styling must never paint outside this block.
                    overflow: NOTE_CONTAINER_STYLE.overflow,
                    contain: NOTE_CONTAINER_STYLE.contain
                }}
                dangerouslySetInnerHTML={{ __html: sanitizeNoteHtml(block.outerHTML) }}
            />
        );
    }

    // Dispatch one block of a container by its structure.
    function renderBlock(block, path, compact) {
        if (isAccordion(block)) return renderAccordion(block, path, compact);
        if (isTable(block)) return renderTable(block, path);
        if (holdsStructure(block)) return renderWrapper(block, path, compact);
        return renderOpaque(block, path);
    }

    var rows = renderContainer(displayDoc.body, [], false);

    // Mode toggle pill style.
    function modePill(active) {
        return {
            flex: 1,
            padding: '8px',
            borderRadius: '8px',
            border: active ? 'none' : '1px solid var(--color-light)',
            backgroundColor: active ? 'var(--color-primary)' : 'var(--color-white)',
            color: active ? '#fff' : 'var(--color-primary)',
            fontSize: '13px',
            fontWeight: '600',
            cursor: 'pointer'
        };
    }

    // Variant selector chip style (text editor).
    function variantChip(active) {
        return {
            padding: '6px 10px',
            borderRadius: '8px',
            border: active ? '2px solid var(--color-primary)' : '1px solid var(--color-light)',
            backgroundColor: active ? 'var(--color-chip)' : 'var(--color-white)',
            color: 'var(--color-dark)',
            fontSize: '12px',
            cursor: 'pointer'
        };
    }

    return (
        <div style={{ marginTop: '12px', padding: '12px', backgroundColor: 'var(--color-lightest)', borderRadius: '8px', border: '1px solid var(--color-light)' }}>
            <div style={{ fontSize: '13px', color: 'var(--color-primary)', marginBottom: '10px', lineHeight: 1.5 }}>
                {pickMode ? t.pickIntro : t.intro}
            </div>

            {!pickMode && (
                <div style={{ display: 'flex', gap: '8px', marginBottom: '10px' }}>
                    <button onClick={function () { setMode('image'); cancelText(); }} disabled={saving} style={modePill(mode === 'image')}>
                        🖼 {t.modeImage}
                    </button>
                    <button onClick={function () { setMode('text'); }} disabled={saving} style={modePill(mode === 'text')}>
                        📝 {t.modeText}
                    </button>
                </div>
            )}

            {!pickMode && editorTarget && (
                <div style={{ marginBottom: '10px', padding: '10px', backgroundColor: 'var(--color-white)', borderRadius: '8px', border: '2px solid var(--color-primary)' }}>
                    <div style={{ fontSize: '13px', fontWeight: '600', color: 'var(--color-dark)', marginBottom: '6px' }}>
                        {t.editorTitle}
                    </div>
                    <textarea
                        value={editorText}
                        onChange={function (e) { setEditorText(e.target.value); }}
                        placeholder={t.editorPlaceholder}
                        rows={3}
                        style={{ width: '100%', boxSizing: 'border-box', padding: '8px', fontSize: '14px', borderRadius: '6px', border: '1px solid var(--color-light)', backgroundColor: 'var(--color-white)', color: 'var(--color-dark)', resize: 'vertical' }}
                    />
                    <div style={{ display: 'flex', flexWrap: 'wrap', gap: '6px', margin: '8px 0' }}>
                        <button onClick={function () { setEditorVariant('plain'); }} style={variantChip(editorVariant === 'plain')}>{t.variantPlain}</button>
                        <button onClick={function () { setEditorVariant('caption'); }} style={variantChip(editorVariant === 'caption')}>{t.variantCaption}</button>
                        <button onClick={function () { setEditorVariant('framed'); }} style={variantChip(editorVariant === 'framed')}>{t.variantFramed}</button>
                    </div>
                    <div style={{ display: 'flex', gap: '8px' }}>
                        <button
                            onClick={confirmText}
                            disabled={editorText.trim() === ''}
                            style={{ flex: 1, padding: '10px', borderRadius: '8px', border: 'none', backgroundColor: editorText.trim() === '' ? '#c4c4c4' : 'var(--color-primary)', color: '#fff', fontSize: '14px', fontWeight: '600', cursor: editorText.trim() === '' ? 'default' : 'pointer' }}
                        >
                            {t.add}
                        </button>
                        <button
                            onClick={cancelText}
                            style={{ flex: 1, padding: '10px', borderRadius: '8px', border: '1px solid var(--color-light)', backgroundColor: 'var(--color-white)', color: 'var(--color-primary)', fontSize: '14px', cursor: 'pointer' }}
                        >
                            {t.cancel}
                        </button>
                    </div>
                </div>
            )}

            {displayBlocks.length === 0 && (
                <div style={{ fontSize: '12px', color: 'var(--color-light)', fontStyle: 'italic', marginBottom: '6px' }}>
                    {t.emptyBody}
                </div>
            )}

            <div style={{ maxHeight: '400px', overflowY: 'auto', backgroundColor: 'var(--color-white)', borderRadius: '8px', padding: '8px', border: '1px solid #E0E8D8' }}>
                {/* Next placeholder number, kept visible while scrolling (image mode only). */}
                {!pickMode && mode === 'image' && (
                    <div style={{
                        position: 'sticky',
                        top: '0',
                        zIndex: 5,
                        backgroundColor: 'var(--color-primary)',
                        color: 'white',
                        padding: '6px 10px',
                        borderRadius: '6px',
                        marginBottom: '8px',
                        fontSize: '13px',
                        fontWeight: 'bold'
                    }}>
                        {t.next}: {placeholderText(nextNumber())}
                    </div>
                )}
                {rows}
                <style dangerouslySetInnerHTML={{ __html:
                    '.note-content-body img { max-width: 100%; height: auto !important; width: auto !important; }'
                }} />
            </div>

            {!pickMode && <div style={{ display: 'flex', gap: '10px', marginTop: '12px', alignItems: 'center' }}>
                <button
                    onClick={handleSave}
                    disabled={saving || insertions.length === 0}
                    style={{
                        flex: 2,
                        padding: '12px',
                        backgroundColor: insertions.length === 0 ? '#c4c4c4' : 'var(--color-primary)',
                        color: 'white',
                        border: 'none',
                        borderRadius: '8px',
                        fontSize: '15px',
                        fontWeight: '600',
                        cursor: (saving || insertions.length === 0) ? 'default' : 'pointer'
                    }}
                >
                    {saving ? t.saving : t.savedCount(insertions.length)}
                </button>
                <button
                    onClick={resetAll}
                    disabled={saving || insertions.length === 0}
                    style={{
                        flex: 1,
                        padding: '12px',
                        backgroundColor: 'var(--color-white)',
                        color: 'var(--color-primary)',
                        border: '1px solid var(--color-light)',
                        borderRadius: '8px',
                        fontSize: '14px',
                        cursor: (saving || insertions.length === 0) ? 'default' : 'pointer'
                    }}
                >
                    {t.reset}
                </button>
            </div>}
        </div>
    );
}

export default BodyPlacer;
