/**
 * Shared option controls for the AI addons (Ask AI, OCR, Compare):
 *
 * - PlacementSelect: where the generated block is written in the note body.
 *     'image' -> below the source image (and anything already attached to it)
 *     'end'   -> at the end of the note
 *     'pick'  -> a position chosen by tapping in a read-only preview of the
 *                note (BodyPlacer in pickMode: gaps between blocks, empty table
 *                cells, gaps inside accordions)
 *   The value is a *placement*: { mode: 'image'|'end'|'pick', target?: {...} }.
 *   Use resolvePlacement() to turn it into an insertAtTarget() target.
 *
 * - OutputLangSelect: the language the model is asked to answer in.
 *     values 'ja' | 'en' | 'auto' (auto = keep the source language; only offered
 *     when the caller passes allowAuto, e.g. OCR transcription).
 *   Use outputLangInstruction() to get the sentence appended to a prompt.
 */

import React, { useState, useEffect, useRef } from 'react';
import BodyPlacer from './BodyPlacer';
import { describeTarget } from '../utils/noteDom';
import { placementAfterBodyChange } from '../utils/placementReset';

var STRINGS = {
    en: {
        placement: 'Insert the result',
        belowImage: 'Below the image',
        belowImageNA: 'Below the image (image is not shown in the note)',
        endOfNote: 'At the end of the note',
        pick: 'At a position I choose',
        pickOpen: 'Choose position…',
        pickChange: 'Change position…',
        pickClose: 'Done',
        pickNone: 'No position chosen yet (falls back to the end of the note).',
        pickChosen: function (s) { return 'Chosen: ' + s; },
        outputLang: 'Answer language',
        langJa: 'Japanese',
        langEn: 'English',
        langAuto: 'Same as the source'
    },
    ja: {
        placement: '結果の挿入位置',
        belowImage: '画像の直下',
        belowImageNA: '画像の直下(画像が本文に表示されていません)',
        endOfNote: '本文の末尾',
        pick: '位置を指定',
        pickOpen: '位置を選ぶ…',
        pickChange: '位置を変更…',
        pickClose: '閉じる',
        pickNone: '位置が未選択です(本文の末尾に挿入されます)。',
        pickChosen: function (s) { return '選択中: ' + s; },
        outputLang: '回答の言語',
        langJa: '日本語',
        langEn: '英語',
        langAuto: '原文と同じ'
    }
};

/** Default placement for an addon: below the image when there is one, else end. */
export function defaultPlacement() {
    return { mode: 'image', target: null };
}

/**
 * Turn a placement + the source image's long_name into an insertAtTarget()
 * target. 'image' without a usable long_name, or 'pick' without a chosen
 * target, fall back to the end of the note (the caller may still fall back
 * again if insertAtTarget() returns false, e.g. the image is not in the body).
 */
export function resolvePlacement(placement, longName) {
    var p = placement || defaultPlacement();
    if (p.mode === 'pick' && p.target) return p.target;
    if (p.mode === 'image' && longName) return { kind: 'image', longName: longName };
    return { kind: 'end' };
}

/**
 * Sentence appended to a free-text prompt so the model answers in the chosen
 * language. Returns '' for 'auto'.
 */
export function outputLangInstruction(outputLang) {
    if (outputLang === 'ja') return ' 回答は必ず日本語で書いてください。';
    if (outputLang === 'en') return ' Write your answer in English.';
    return '';
}

function radioRow(checked, onChange, label, disabled, key) {
    return (
        <label key={key} style={{ display: 'flex', alignItems: 'center', gap: '6px', cursor: disabled ? 'default' : 'pointer', fontSize: '13px', color: disabled ? 'var(--color-light)' : 'var(--color-primary)' }}>
            <input type="radio" checked={checked} onChange={onChange} disabled={disabled} />
            {label}
        </label>
    );
}

/**
 * @param {Object} props
 * @param {Object} props.value - placement { mode, target }
 * @param {Function} props.onChange - (placement) => void
 * @param {boolean} props.hasImage - whether a source image is embedded in the note
 * @param {string} props.rawBody
 * @param {string} props.displayBody
 * @param {string} [props.lang]
 */
export function PlacementSelect(props) {
    var t = STRINGS[props.lang] || STRINGS.en;
    var value = props.value || defaultPlacement();
    var onChange = props.onChange;
    var hasImage = !!props.hasImage;
    var openState = useState(false);
    var open = openState[0];
    var setOpen = openState[1];

    // A position picked by tapping points into one specific body. When the
    // body is renewed (changed elsewhere, or reloaded after a save) the old
    // pick may point somewhere else or nowhere, so drop it and show the
    // "no position chosen yet" state. Not applied on the first render.
    var lastBody = useRef(props.rawBody);
    useEffect(function () {
        if (lastBody.current === props.rawBody) return;
        var prevBody = lastBody.current;
        lastBody.current = props.rawBody;
        var next = placementAfterBodyChange(value, prevBody, props.rawBody);
        if (next !== value) onChange(next);
    }, [props.rawBody]);

    // 'image' without an embedded image behaves (and is shown) as 'end', which
    // is exactly what resolvePlacement() does at save time.
    var shownMode = (value.mode === 'image' && !hasImage) ? 'end' : value.mode;

    function setMode(mode) {
        onChange({ mode: mode, target: value.target || null });
        if (mode === 'pick' && !value.target) setOpen(true);
        if (mode !== 'pick') setOpen(false);
    }

    return (
        <div style={{ margin: '10px 0' }}>
            <div style={{ fontSize: '13px', fontWeight: '600', color: 'var(--color-dark)', marginBottom: '4px' }}>{t.placement}</div>
            <div style={{ display: 'flex', flexDirection: 'column', gap: '4px' }}>
                {radioRow(shownMode === 'image', function () { setMode('image'); }, hasImage ? t.belowImage : t.belowImageNA, !hasImage, 'image')}
                {radioRow(shownMode === 'end', function () { setMode('end'); }, t.endOfNote, false, 'end')}
                {radioRow(shownMode === 'pick', function () { setMode('pick'); }, t.pick, false, 'pick')}
            </div>
            {value.mode === 'pick' && (
                <div style={{ marginTop: '6px' }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: '8px', flexWrap: 'wrap' }}>
                        <span style={{ fontSize: '12px', color: value.target ? 'var(--color-primary)' : 'var(--color-danger)' }}>
                            {value.target ? t.pickChosen(describeTarget(value.target, props.lang)) : t.pickNone}
                        </span>
                        <button
                            onClick={function () { setOpen(!open); }}
                            style={{ padding: '6px 10px', borderRadius: '8px', border: '1px solid var(--color-light)', backgroundColor: 'var(--color-white)', color: 'var(--color-primary)', fontSize: '12px', cursor: 'pointer' }}
                        >
                            {open ? t.pickClose : (value.target ? t.pickChange : t.pickOpen)}
                        </button>
                    </div>
                    {open && (
                        <BodyPlacer
                            pickMode
                            rawBody={props.rawBody}
                            displayBody={props.displayBody}
                            picked={value.target}
                            onPick={function (target) { onChange({ mode: 'pick', target: target }); setOpen(false); }}
                            lang={props.lang}
                        />
                    )}
                </div>
            )}
        </div>
    );
}

/**
 * @param {Object} props
 * @param {string} props.value - 'ja' | 'en' | 'auto'
 * @param {Function} props.onChange
 * @param {boolean} [props.allowAuto]
 * @param {string} [props.lang]
 */
export function OutputLangSelect(props) {
    var t = STRINGS[props.lang] || STRINGS.en;
    var value = props.value;
    var onChange = props.onChange;
    return (
        <div style={{ margin: '10px 0' }}>
            <div style={{ fontSize: '13px', fontWeight: '600', color: 'var(--color-dark)', marginBottom: '4px' }}>{t.outputLang}</div>
            <div style={{ display: 'flex', gap: '14px', flexWrap: 'wrap' }}>
                {props.allowAuto && radioRow(value === 'auto', function () { onChange('auto'); }, t.langAuto, false, 'auto')}
                {radioRow(value === 'ja', function () { onChange('ja'); }, t.langJa, false, 'ja')}
                {radioRow(value === 'en', function () { onChange('en'); }, t.langEn, false, 'en')}
            </div>
        </div>
    );
}
