import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { codedErrorMessage } from '../frontend/src/constants/apiMessages.js';
import { patchBodyIfUnchanged } from '../frontend/src/utils/bodyGuard.js';

const component = name => readFileSync(new URL('../frontend/src/components/' + name + '.jsx', import.meta.url), 'utf8');
const uploader = component('Uploader');
const dashboard = component('Dashboard');

// Run Uploader's plain JS handlers without loading JSX or mounting React.
function uploaderHandlers(bindings) {
    const start = uploader.indexOf('    function updateBody(');
    const end = uploader.indexOf('    function handleSavePlacements(');
    assert.ok(start >= 0 && end > start);
    return new Function(...Object.keys(bindings), uploader.slice(start, end) +
        '\nreturn { guardedPatch, loadExperimentDetails };')(...Object.values(bindings));
}

test('exact body match patches only after reading; even trailing whitespace is a conflict', async () => {
    for (const rawBody of ['<p>note</p>', '']) {
        const calls = [];
        const patch = async () => { calls.push('PATCH'); };
        const read = async () => { calls.push('GET'); return rawBody; };
        assert.equal(await patchBodyIfUnchanged(rawBody, read, patch), null);
        assert.deepEqual(calls, ['GET', 'PATCH']);
        calls.length = 0;
        assert.deepEqual(await patchBodyIfUnchanged(rawBody, async () => rawBody + ' ', patch), { body: rawBody + ' ' });
        assert.deepEqual(calls, []);
    }
});

test('a failed read never patches and a failed patch rejects', async () => {
    const failure = new Error('request failed');
    await assert.rejects(patchBodyIfUnchanged('', async () => { throw failure; },
        async () => assert.fail('PATCH after failed GET')), failure);
    await assert.rejects(patchBodyIfUnchanged('', async () => '',
        async () => { throw failure; }), failure);
});

test('all four note saves go through the guard supplied by Uploader', () => {
    assert.match(uploader, /function handleSavePlacements\(newBody\)[^{]*\{[^}]*guardedPatch\(newBody\)/);
    assert.match(uploader, /<AddonComponent[\s\S]*?guardedPatch=\{guardedPatch\}/);
    assert.match(uploader, /function guardedPatch\(newBody\)[\s\S]*?patchBodyIfUnchanged\(rawBody,/);
    for (const [name, save, body] of [
        ['ImageQA', 'handleSave', 'newBody'],
        ['ImageOCR', 'handleAppend', 'newBody'],
        ['ImageCompare', 'handleSave', 'doc.body.innerHTML'],
    ]) {
        const source = component(name);
        const handler = source.slice(source.indexOf('function ' + save + '()'), source.indexOf('// --- Rendering ---'));
        assert.ok(handler.includes('props.guardedPatch(' + body + ')'), name);
        assert.doesNotMatch(source, /patchExperiment/);
    }
});

function localizedStrings(source, lang) {
    const strings = source.match(/^var STRINGS = \{[\s\S]+?^\};/m);
    const select = source.match(/^    var t = (STRINGS\[.+);$/m);
    assert.ok(strings && select);
    return new Function('lang', 'props', strings[0] + '\nreturn ' + select[1])(lang, { lang });
}

test('placement save errors use the selected language prefix', () => {
    const handler = uploader.match(/^    function handleSavePlacements\(newBody\) \{[\s\S]+?^    \}/m);
    assert.ok(handler);
    const message = handler[0].match(/setErrorMsg\((.+)\);/);
    assert.ok(message);
    const errorText = new Function('t', 'msg', 'return ' + message[1]);
    assert.equal(errorText(localizedStrings(uploader, 'en'), 'detail'), 'Failed to save placeholders: detail');
    assert.equal(errorText(localizedStrings(uploader, 'ja'), '詳細'), 'プレースホルダーを保存できませんでした: 詳細');
});

test('image save errors use the selected language prefix and stay red', () => {
    for (const name of ['ImageQA', 'ImageOCR', 'ImageCompare']) {
        const source = component(name);
        const message = source.match(/setNotice\((.+ \+ msg)\);/);
        const style = source.match(/color: (aiError [^\n]+?) \}\}/);
        assert.ok(message && style, name);
        const errorText = new Function('t', 'msg', 'return ' + message[1]);
        const noticeColor = new Function('t', 'notice', 'aiError', 'return ' + style[1]);
        for (const [lang, expected] of [['en', 'Error: detail'], ['ja', 'エラー: detail']]) {
            const t = localizedStrings(source, lang);
            const notice = errorText(t, 'detail');
            assert.equal(notice, expected, name);
            assert.equal(noticeColor(t, notice, null), 'var(--color-danger)', name);
            assert.equal(noticeColor(t, t.selectSome || t.needImages, null), 'var(--color-primary)', name);
            assert.equal(noticeColor(t, '', new Error('AI failed')), 'var(--color-danger)', name);
        }
    }
});

test('a conflict updates only the body and preview; a second save adds the draft to the new body', async () => {
    let rawBody = '<p>original</p>';
    let displayBody = rawBody;
    const serverBody = '<p>edited elsewhere</p>';
    const draft = '<p>answer to keep</p>';
    const patches = [];
    const allUploads = [];
    const readFailure = { response: { data: { code: 'relay_busy' } } };
    let failRead = false;
    const bindings = {
        api: {
            async getExperiment(id) {
                assert.equal(id, 7);
                if (failRead) throw readFailure;
                return { body: serverBody };
            },
            async patchExperiment(id, data) { assert.equal(id, 7); patches.push(data); },
        },
        experiment: { id: 7 },
        lang: 'ja',
        t: { bodyChanged: 'conflict', bodyCheckError: 'read failed' },
        allUploads,
        patchBodyIfUnchanged,
        codedErrorMessage,
        rewriteBodyForLazyImages(body, uploads) { assert.equal(uploads, allUploads); return 'display ' + body; },
        setRawBody(body) { rawBody = body; },
        setExperimentBody(body) { displayBody = body; },
        setLoadingDetails() { assert.fail('a conflict must keep the panels mounted'); },
        setAllUploads() { assert.fail('a conflict must not replace the uploads'); },
        setDetailsError() { assert.fail('a conflict must not hide the panels'); },
    };

    failRead = true;
    await assert.rejects(uploaderHandlers({ ...bindings, rawBody }).guardedPatch(rawBody + draft),
        { message: 'いま混み合っています。少し待ってからもう一度試してください。' });
    assert.equal(rawBody, '<p>original</p>');
    assert.equal(displayBody, rawBody);
    failRead = false;

    await assert.rejects(uploaderHandlers({ ...bindings, rawBody }).guardedPatch(rawBody + draft), /conflict/);
    assert.deepEqual(patches, []);
    assert.equal(rawBody, serverBody);
    assert.equal(displayBody, 'display ' + serverBody);
    await uploaderHandlers({ ...bindings, rawBody }).guardedPatch(rawBody + draft);
    assert.deepEqual(patches, [{ body: serverBody + draft }]);
});

test('detail load failures keep the last body and success clears the error on retry', async () => {
    let fail = '';
    let rawBody = '';
    let detailsError = null;
    let body = 'first body';
    const loading = [];
    const error = new Error('could not load details');
    const { loadExperimentDetails } = uploaderHandlers({
        api: {
            async getExperiment() {
                if (fail === 'experiment') throw error;
                return { body };
            },
            async getUploads() {
                if (fail === 'uploads') throw error;
                return [];
            },
        },
        experiment: { id: 7 },
        console: { error() {} },
        setLoadingDetails(value) { loading.push(value); },
        rewriteBodyForLazyImages(html) { return html; },
        setRawBody(value) { rawBody = value; },
        setExperimentBody() {},
        setAllUploads() {},
        setDetailsError(value) { detailsError = value; },
    });
    fail = 'experiment';
    await loadExperimentDetails();
    assert.equal(detailsError, error);
    assert.equal(rawBody, '');
    fail = '';
    await loadExperimentDetails();
    assert.equal(detailsError, null);
    assert.equal(rawBody, 'first body');
    body = 'saved body';
    fail = 'uploads';
    await loadExperimentDetails();
    assert.equal(detailsError, error);
    assert.equal(rawBody, 'first body');
    fail = '';
    await loadExperimentDetails();
    assert.equal(detailsError, null);
    assert.equal(rawBody, 'saved body');
    assert.deepEqual(loading, [true, false, true, false, true, false, true, false]);
});

test('the detail error shows bilingual recovery and hides the note-writing panels', () => {
    assert.match(uploader, /!loadingDetails && detailsError && \([\s\S]*?codedErrorMessage\(detailsError, lang\) \|\| t\.detailsLoadError[\s\S]*?onClick=\{loadExperimentDetails\}>\{t\.reloadDetails\}/);
    assert.match(uploader, /showPlacer && !loadingDetails && !detailsError && \([\s\S]*?<BodyPlacer/);
    assert.match(uploader, /if \(!openAddons\[addon\.id\] \|\| loadingDetails \|\| detailsError\) return null;[\s\S]*?<AddonComponent/);
    assert.match(uploader, /detailsLoadError: 'Could not load the note and its attachments/);
    assert.match(uploader, /detailsLoadError: '本文と添付ファイルを読み込めませんでした。/);
    assert.match(uploader, /reloadDetails: 'Reload'/);
    assert.match(uploader, /reloadDetails: '読み直す'/);
    assert.match(uploader, /bodyChanged: 'The note content changed elsewhere/);
    assert.match(uploader, /bodyChanged: '本文がほかで変わりました。/);
    assert.match(uploader, /onSaved=\{loadExperimentDetails\}/);
});

test('Dashboard surfaces an experiment list failure and offers the existing reload action', () => {
    assert.match(dashboard, /api\.getExperiments\(actualLimit, 0\)\s*\]\)/);
    assert.match(dashboard, /setError\(codedErrorMessage\(err, lang\) \|\| t\.loadError\)/);
    assert.match(dashboard, /setLoading\(true\);\s+setError\(null\);/);
    assert.match(dashboard, /\{error && \([\s\S]*?role="alert">\{error\}[\s\S]*?onClick=\{reloadWithNewLimit\}>\{t\.reload\}/);
    assert.match(dashboard, /!loading && !error && experiments\.length === 0/);
    for (const [method, fallback] of [['getTags', '[]'], ['getCategories', '[]'], ['getCurrentUser', 'null']]) {
        assert.ok(dashboard.includes('api.' + method + '().catch(function() { return ' + fallback + '; })'));
    }
});
