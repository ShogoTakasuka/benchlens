/**
 * ImageCompare addon
 *
 * Compare / critique images by role. Each selected image is a Reference or a
 * Subject; the model receives references first, then subjects, with the order
 * and roles described in the prompt. Tasks: critique (evaluate subjects against
 * references), compare (similarities/differences), or a free prompt.
 *
 * Result is appended below the (first) subject image in the note, stacked under
 * any existing content, labelled with its source feature.
 *
 * Uses the shared vision backend via api.askLLM (capability-gated).
 *
 * @module ImageCompare
 */

import React, { useState, useEffect } from 'react';
import LazyThumb from './LazyThumb';
import { parseBody, insertAtTarget } from '../utils/noteDom';
import { PlacementSelect, OutputLangSelect, defaultPlacement, resolvePlacement, outputLangInstruction } from './LLMOptions';
import { llmStatusMessage, llmWorkError } from '../constants/llmMessages';
import { codedErrorMessage } from '../constants/apiMessages';
import { prepareAIImages } from '../utils/llmImages';
import { formatLlmTag } from '../utils/llmTag';

var STRINGS = {
    en: {
        checking: 'Checking LLM...',
        errorPrefix: 'Error: ',
        existing: 'Images in note',
        newlySelected: 'Newly selected images',
        noImages: 'No images. Attach images to the note or select some above.',
        roleRef: 'Reference',
        roleSub: 'Subject',
        refLabel: 'type / class',
        task: 'Task',
        tCritique: 'Critique (subject vs reference)',
        tCompare: 'Compare (similarities / differences)',
        tClassify: 'Classify (identify the subject using labeled references)',
        tFree: 'Free prompt',
        extra: 'Extra instructions (optional)',
        freePrompt: 'Your prompt',
        run: 'Run',
        running: 'Running...',
        needRoles: 'Select at least one Reference and one Subject.',
        needClassify: 'For Classify, label at least one reference (type name) and select a subject.',
        needImages: 'Select at least one image.',
        needPrompt: 'Enter a prompt.',
        result: 'Result',
        save: 'Save to note',
        saving: 'Saving...',
        saved: 'Saved to the note.'
    },
    ja: {
        checking: 'LLM確認中...',
        errorPrefix: 'エラー: ',
        existing: 'ノート内の画像',
        newlySelected: '新規選択した画像',
        noImages: '画像がありません。ノートに画像を添付するか、上で選択してください。',
        roleRef: '参照',
        roleSub: '対象',
        refLabel: '種類・ラベル',
        task: 'タスク',
        tCritique: '批評（対象を参照基準で評価）',
        tCompare: '比較（相違点・共通点）',
        tClassify: '分類（ラベル付き参照で対象の種類を判定）',
        tFree: '自由記述',
        extra: '追加の指示（任意）',
        freePrompt: 'プロンプト',
        run: '実行',
        running: '実行中...',
        needRoles: '参照と対象を1枚以上ずつ選んでください。',
        needClassify: '分類には、参照に種類名を付け、対象を選んでください。',
        needImages: '画像を1枚以上選んでください。',
        needPrompt: 'プロンプトを入力してください。',
        result: '結果',
        save: 'ノートに保存',
        saving: '保存中...',
        saved: 'ノートに保存しました。'
    }
};


/** Build the note block (provenance label + task + result), all escaped. */
function buildCompareBlock(doc, task, answer, llmTag) {
    var wrap = doc.createElement('div');
    wrap.setAttribute('style', 'border-left:3px solid #5A7863;padding:4px 10px;margin:6px 0;background:#f4f9ee;font-size:13px;');
    var tag = doc.createElement('div');
    tag.setAttribute('style', 'font-size:11px;font-weight:bold;color:#90AB8B;margin-bottom:3px;');
    tag.textContent = '🔍 Compare & Critique' + llmTag;
    wrap.appendChild(tag);
    var q = doc.createElement('p');
    q.setAttribute('style', 'margin:0 0 4px 0;');
    var qb = doc.createElement('strong');
    qb.textContent = 'Task: ';
    q.appendChild(qb);
    q.appendChild(doc.createTextNode(task));
    var a = doc.createElement('p');
    a.setAttribute('style', 'margin:0;white-space:pre-wrap;');
    a.appendChild(doc.createTextNode(answer));
    wrap.appendChild(q);
    wrap.appendChild(a);
    return wrap;
}

function ImageCompare(props) {
    var api = props.api;
    var experiment = props.experiment;
    var existingImages = props.existingImages || [];
    var newFiles = props.newFiles || [];
    var newPreviews = props.newPreviews || [];
    var rawBody = props.rawBody || '';
    var t = STRINGS[props.lang] || STRINGS.en;
    var onSaved = props.onSaved;

    var statusState = useState(null);
    var status = statusState[0];
    var setStatus = statusState[1];

    // key -> role ('reference' | 'subject'). key = 'e:'+id or 'n:'+idx.
    var selectedState = useState({});
    var selected = selectedState[0];
    var setSelected = selectedState[1];

    // key -> class/type label (used for reference images, esp. for Classify).
    var labelsState = useState({});
    var labels = labelsState[0];
    var setLabels = labelsState[1];

    var taskState = useState('critique');
    var task = taskState[0];
    var setTask = taskState[1];

    var extraState = useState('');
    var extra = extraState[0];
    var setExtra = extraState[1];

    var runningState = useState(false);
    var running = runningState[0];
    var setRunning = runningState[1];

    var resultState = useState(null); // { task, answer, subjectLongName }
    var result = resultState[0];
    var setResult = resultState[1];

    var savingState = useState(false);
    var saving = savingState[0];
    var setSaving = savingState[1];

    var noticeState = useState('');
    var notice = noticeState[0];
    var setNotice = noticeState[1];
    var [aiError, setAiError] = useState(null);

    // Where the result block is written, and which language the model answers in.
    var placementState = useState(defaultPlacement());
    var placement = placementState[0];
    var setPlacement = placementState[1];
    var outputLangState = useState(props.lang === 'ja' ? 'ja' : 'en');
    var outputLang = outputLangState[0];
    var setOutputLang = outputLangState[1];

    useEffect(function () {
        api.getLLMStatus().then(setStatus);
    }, []);

    function toggleSelect(key) {
        var next = Object.assign({}, selected);
        if (next[key]) delete next[key]; else next[key] = 'reference';
        setSelected(next);
    }
    function setRole(key, role) {
        var next = Object.assign({}, selected);
        next[key] = role;
        setSelected(next);
    }
    function setLabel(key, value) {
        var next = Object.assign({}, labels);
        next[key] = value;
        setLabels(next);
    }

    // Collect selected images with references first.
    function collectSelected() {
        var refs = [], subs = [];
        existingImages.forEach(function (u) {
            var k = 'e:' + u.id;
            if (selected[k]) {
                (selected[k] === 'subject' ? subs : refs).push({
                    role: selected[k], longName: u.long_name, label: u.real_name, cls: (labels[k] || '').trim(),
                    blob: api.getUploadBytes(experiment.id, u.id)
                });
            }
        });
        newFiles.forEach(function (f, idx) {
            var k = 'n:' + idx;
            if (selected[k]) {
                (selected[k] === 'subject' ? subs : refs).push({
                    role: selected[k], longName: null, label: f.name, cls: (labels[k] || '').trim(),
                    blob: f
                });
            }
        });
        var ordered = refs.concat(subs);
        return Promise.all(ordered.map(function (it) { return it.blob; })).then(function (blobs) {
            return { items: ordered, blobs: blobs, refCount: refs.length, subCount: subs.length };
        });
    }

    function buildPrompt(items, refCount, subCount) {
        var order = items.map(function (it, i) {
            var role = it.role === 'subject' ? 'SUBJECT' : 'REFERENCE';
            var cls = (it.role === 'reference' && it.cls) ? ' = "' + it.cls + '"' : '';
            return (i + 1) + '. [' + role + cls + '] ' + it.label;
        }).join('\n');
        var head = 'You are given ' + refCount + ' reference image(s) followed by ' + subCount +
            ' subject image(s), in this order:\n' + order + '\n\n';
        var body;
        if (task === 'compare') {
            body = 'Compare the subject image(s) with the reference image(s). List the key similarities and differences (composition, structure, features, proportions, colour/values). Be specific and organised.';
        } else if (task === 'classify') {
            body = 'The reference images are labeled examples of known categories/types. ' +
                'Classify each subject image into the single best-matching reference category based on visual evidence. ' +
                'For each subject, state the chosen category, describe the distinguishing visual features that justify it, ' +
                'and give a confidence (high / medium / low). If it fits no category well, say so and give the closest match with reasoning.';
        } else if (task === 'free') {
            body = extra.trim() || 'Describe and compare these images.';
        } else {
            body = 'Critique each subject image relative to the reference(s). Evaluate accuracy of proportions, form, values/shading, and detail. Give specific strengths and concrete, actionable improvements. Be constructive.';
        }
        if (task !== 'free' && extra.trim()) {
            body += '\n\nAdditional instructions: ' + extra.trim();
        }
        return head + body + outputLangInstruction(outputLang);
    }

    function taskSummary(refCount, subCount) {
        var name = task === 'compare' ? 'Compare' : (task === 'classify' ? 'Classify' : (task === 'free' ? 'Free' : 'Critique'));
        var base = name + ' (' + refCount + ' reference, ' + subCount + ' subject)';
        if (extra.trim()) base += ' — ' + extra.trim();
        return base;
    }

    function handleRun() {
        setNotice('');
        setAiError(null);
        var keys = Object.keys(selected);
        if (keys.length === 0) { setNotice(t.needImages); return; }
        var subCount = keys.filter(function (k) { return selected[k] === 'subject'; }).length;
        var refCount = keys.length - subCount;
        if (task === 'classify') {
            var labeledRefs = keys.filter(function (k) { return selected[k] === 'reference' && (labels[k] || '').trim(); }).length;
            if (labeledRefs === 0 || subCount === 0) { setNotice(t.needClassify); return; }
        } else if (task !== 'free') {
            if (refCount === 0 || subCount === 0) { setNotice(t.needRoles); return; }
        }
        if (task === 'free' && !extra.trim()) { setNotice(t.needPrompt); return; }

        setRunning(true);
        setResult(null);
        collectSelected().then(async function (data) {
            var payload = await prepareAIImages(data.blobs);
            var prompt = buildPrompt(data.items, data.refCount, data.subCount);
            var firstSubject = null;
            for (var i = 0; i < data.items.length; i++) {
                if (data.items[i].role === 'subject' && data.items[i].longName) { firstSubject = data.items[i].longName; break; }
            }
            return api.askLLM(prompt, payload, null, props.lang).then(function (res) {
                setResult({ task: taskSummary(data.refCount, data.subCount), answer: res.answer || '', subjectLongName: firstSubject, llmTag: formatLlmTag(res) });
                setRunning(false);
            });
        }).catch(function (err) {
            setRunning(false);
            setAiError(err);
        });
    }

    function handleSave() {
        if (!result) return;
        setSaving(true);
        setNotice('');
        setAiError(null);
        var doc = parseBody(rawBody);
        var block = buildCompareBlock(doc, result.task, result.answer, result.llmTag);
        // Below the first subject image (default), end of note, or a picked
        // position; fall back to the end when the target cannot be resolved.
        if (!insertAtTarget(doc, resolvePlacement(placement, result.subjectLongName), block)) {
            insertAtTarget(doc, { kind: 'end' }, block);
        }
        props.guardedPatch(doc.body.innerHTML)
            .then(function () {
                setSaving(false);
                setResult(null);
                setSelected({});
                setNotice(t.saved);
                if (onSaved) onSaved();
            })
            .catch(function (err) {
                setSaving(false);
                var msg = codedErrorMessage(err, props.lang) || ((err.response && err.response.data && err.response.data.detail) || err.message || 'Error');
                setNotice(t.errorPrefix + msg);
            });
    }

    // --- Rendering ---
    if (status === null) return <div style={{ color: 'var(--color-primary)', padding: '10px' }}>{t.checking}</div>;
    if (!status.enabled) {
        return <div style={{ color: '#8a6d3b', backgroundColor: '#fcf8e3', padding: '10px', borderRadius: '8px', fontSize: '13px' }}>{llmStatusMessage(status, props.lang)}</div>;
    }

    var hasImages = existingImages.length > 0 || newFiles.length > 0;

    function roleBtn(key, role, label) {
        var active = selected[key] === role;
        return (
            <button onClick={function (e) { e.stopPropagation(); setRole(key, role); }}
                style={{ flex: '1 1 max-content', minWidth: 0, maxWidth: '100%', overflowWrap: 'anywhere', padding: '2px 4px', fontSize: '10px', fontWeight: '700', border: 'none', borderRadius: '4px', cursor: 'pointer', backgroundColor: active ? (role === 'subject' ? 'var(--color-primary)' : 'var(--color-light)') : '#e6e6e6', color: active ? 'white' : '#666' }}>
                {label}
            </button>
        );
    }

    function tile(key, thumbNode, label) {
        var on = !!selected[key];
        return (
            <div key={key} style={{ border: on ? '2px solid var(--color-primary)' : '2px solid transparent', borderRadius: '8px', padding: '4px', backgroundColor: on ? 'var(--color-chip)' : 'var(--color-white)' }}>
                <div onClick={function () { toggleSelect(key); }} style={{ cursor: 'pointer' }}>
                    {thumbNode}
                    <div style={{ fontSize: '11px', color: 'var(--color-primary)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', marginTop: '4px' }}>{label}</div>
                </div>
                {on && (
                    <div style={{ display: 'flex', flexWrap: 'wrap', gap: '3px', marginTop: '4px' }}>
                        {roleBtn(key, 'reference', t.roleRef)}
                        {roleBtn(key, 'subject', t.roleSub)}
                    </div>
                )}
                {on && selected[key] === 'reference' && (
                    <input
                        type="text"
                        value={labels[key] || ''}
                        onChange={function (e) { setLabel(key, e.target.value); }}
                        onClick={function (e) { e.stopPropagation(); }}
                        placeholder={t.refLabel}
                        style={{ width: '100%', boxSizing: 'border-box', marginTop: '4px', padding: '3px 5px', fontSize: '11px', borderRadius: '4px', border: '1px solid var(--color-light)' }}
                    />
                )}
            </div>
        );
    }

    var radioLabel = { display: 'flex', alignItems: 'center', gap: '6px', cursor: 'pointer', fontSize: '13px', color: 'var(--color-primary)' };

    return (
        <div>
            {!hasImages && <div style={{ color: 'var(--color-light)', fontStyle: 'italic', fontSize: '13px' }}>{t.noImages}</div>}

            {existingImages.length > 0 && (
                <div style={{ marginBottom: '10px' }}>
                    <div style={{ fontSize: '13px', fontWeight: '600', color: 'var(--color-dark)', marginBottom: '6px' }}>{t.existing}</div>
                    <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(90px, 1fr))', gap: '8px' }}>
                        {existingImages.map(function (u) {
                            return tile('e:' + u.id, <LazyThumb uploadId={u.id} alt={u.real_name} />, u.real_name);
                        })}
                    </div>
                </div>
            )}

            {newFiles.length > 0 && (
                <div style={{ marginBottom: '10px' }}>
                    <div style={{ fontSize: '13px', fontWeight: '600', color: 'var(--color-dark)', marginBottom: '6px' }}>{t.newlySelected}</div>
                    <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(90px, 1fr))', gap: '8px' }}>
                        {newFiles.map(function (f, idx) {
                            return tile('n:' + idx, <div style={{ width: '100%', height: '70px', borderRadius: '6px', border: '2px solid var(--color-light)', backgroundColor: '#f0f0f0', backgroundImage: newPreviews[idx] ? 'url(' + newPreviews[idx] + ')' : 'none', backgroundSize: 'cover', backgroundPosition: 'center' }} />, f.name);
                        })}
                    </div>
                </div>
            )}

            {hasImages && (
                <div>
                    <div style={{ fontSize: '13px', fontWeight: '600', color: 'var(--color-dark)', margin: '8px 0 4px 0' }}>{t.task}</div>
                    <div style={{ display: 'flex', flexDirection: 'column', gap: '4px', marginBottom: '8px' }}>
                        <label style={radioLabel}><input type="radio" name="cmptask" checked={task === 'critique'} onChange={function () { setTask('critique'); }} />{t.tCritique}</label>
                        <label style={radioLabel}><input type="radio" name="cmptask" checked={task === 'compare'} onChange={function () { setTask('compare'); }} />{t.tCompare}</label>
                        <label style={radioLabel}><input type="radio" name="cmptask" checked={task === 'classify'} onChange={function () { setTask('classify'); }} />{t.tClassify}</label>
                        <label style={radioLabel}><input type="radio" name="cmptask" checked={task === 'free'} onChange={function () { setTask('free'); }} />{t.tFree}</label>
                    </div>
                    <textarea
                        value={extra}
                        onChange={function (e) { setExtra(e.target.value); }}
                        placeholder={task === 'free' ? t.freePrompt : t.extra}
                        rows={2}
                        style={{ width: '100%', boxSizing: 'border-box', padding: '8px', borderRadius: '6px', border: '1px solid var(--color-light)', fontSize: '14px', resize: 'vertical' }}
                    />
                    <OutputLangSelect value={outputLang} onChange={setOutputLang} lang={props.lang} />
                    <button onClick={handleRun} disabled={running}
                        style={{ width: '100%', padding: '12px', marginTop: '8px', backgroundColor: running ? '#c4c4c4' : 'var(--color-primary)', color: 'white', border: 'none', borderRadius: '8px', fontSize: '15px', fontWeight: '600', cursor: running ? 'default' : 'pointer' }}>
                        {running ? t.running : t.run}
                    </button>
                </div>
            )}

            {(notice || aiError) && <div style={{ marginTop: '10px', fontSize: '13px', color: aiError || notice.indexOf(t.errorPrefix) === 0 ? 'var(--color-danger)' : 'var(--color-primary)' }}>{aiError ? (codedErrorMessage(aiError, props.lang) || llmWorkError(aiError, props.lang)) : notice}</div>}

            {result && (
                <div style={{ marginTop: '14px' }}>
                    <div style={{ fontSize: '13px', fontWeight: '600', color: 'var(--color-dark)', marginBottom: '6px' }}>{t.result}</div>
                    <div style={{ borderLeft: '3px solid var(--color-primary)', padding: '6px 10px', backgroundColor: 'var(--color-panel2)', borderRadius: '4px' }}>
                        <div style={{ fontSize: '12px', color: 'var(--color-light)', marginBottom: '4px' }}>{result.task}</div>
                        <div style={{ fontSize: '13px', color: 'var(--color-dark)', whiteSpace: 'pre-wrap' }}>{result.answer}</div>
                    </div>
                    <PlacementSelect
                        value={placement}
                        onChange={setPlacement}
                        hasImage={!!result.subjectLongName && rawBody.indexOf('f=' + result.subjectLongName) >= 0}
                        rawBody={rawBody}
                        displayBody={props.displayBody}
                        lang={props.lang}
                    />
                    <button onClick={handleSave} disabled={saving}
                        style={{ width: '100%', padding: '12px', marginTop: '8px', backgroundColor: saving ? '#c4c4c4' : 'var(--color-primary)', color: 'white', border: 'none', borderRadius: '8px', fontSize: '15px', fontWeight: '600', cursor: saving ? 'default' : 'pointer' }}>
                        {saving ? t.saving : t.save}
                    </button>
                </div>
            )}
        </div>
    );
}

export default ImageCompare;
