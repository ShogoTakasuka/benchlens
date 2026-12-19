import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { llmStatusMessage } from '../frontend/src/constants/llmMessages.js';

// Substitute axios at import time so the real API method runs without a server
// or frontend dependencies. Keep its other imports pointing at their files.
const apiUrl = new URL('../frontend/src/api/elabApi.js', import.meta.url);
const axiosUrl = 'data:text/javascript,' + encodeURIComponent(`
    export default {
        get: (...args) => globalThis.fetch(...args),
        create: () => ({ interceptors: { request: { use() {} } } })
    };
`);
const source = readFileSync(apiUrl, 'utf8')
    .replace("from 'axios'", `from '${axiosUrl}'`)
    .replace(/from '(\.\.?\/[^']+)'/g, (_, path) => {
        const url = new URL(path.endsWith('.js') ? path : path + '.js', apiUrl);
        return `from '${url.href}'`;
    });
const { ElabApi } = await import('data:text/javascript,' + encodeURIComponent(
    source + '\n//# sourceURL=' + apiUrl.href
));

function httpError(status) {
    return Object.assign(new Error('HTTP error'), { response: { status } });
}

function statusChecks(t) {
    const replies = [];
    const events = [];
    t.mock.method(globalThis, 'fetch', async path => {
        events.push(path);
        const reply = replies.shift();
        if (reply instanceof Error) throw reply;
        return { data: reply };
    });
    t.mock.method(globalThis, 'setTimeout', (resolve, delay) => {
        events.push(delay);
        queueMicrotask(resolve);
    });
    return async function check(api, responses, expected, retry = false) {
        replies.push(...responses);
        events.length = 0;
        const result = api.getLLMStatus();
        assert.ok(result instanceof Promise);
        assert.deepEqual(await result, expected);
        assert.deepEqual(events, retry
            ? ['/api/llm/status', 1500, '/api/llm/status']
            : ['/api/llm/status']);
        assert.equal(replies.length, 0);
    };
}

const enabled = { enabled: true, reason: null };
const aiOff = { enabled: false, reason: 'ai_off' };
const busy = { enabled: false, reason: 'commands_busy', transient: true };
const unreachable = { enabled: false, reason: 'llm_status_unreachable', transient: true };

test('retries once after a 429, 5xx, or a failure without a response', async t => {
    const check = statusChecks(t);
    for (const failure of [httpError(429), httpError(503), new Error('Network error')]) {
        const api = new ElabApi('/api/elabftw');
        await check(api, [failure, enabled], enabled, true);
        await check(api, [httpError(503), httpError(503)], enabled, true);
    }
});

test('reports transient failures without caching them', async t => {
    const check = statusChecks(t);
    const api = new ElabApi('/api/elabftw');
    await check(api, [httpError(429), httpError(429)], busy, true);
    await check(api, [httpError(503), new Error('Network error')], unreachable, true);
    await check(api, [enabled], enabled);
});

test('uses fresh disabled and 401 results even with a previous enabled status', async t => {
    const check = statusChecks(t);
    const api = new ElabApi('/api/elabftw');
    await check(api, [enabled], enabled);
    await check(api, [httpError(401)], { enabled: false, reason: 'error' });
    await check(api, [httpError(429), httpError(401)], { enabled: false, reason: 'error' }, true);
    await check(api, [aiOff], aiOff);
    await check(api, [httpError(429), httpError(429)], aiOff, true);
    await check(api, [httpError(503), aiOff], aiOff, true);
});

test('a new connection has no cached status', async t => {
    const check = statusChecks(t);
    await check(new ElabApi('/api/elabftw'), [enabled], enabled);
    await check(new ElabApi('/api/elabftw'), [httpError(503), httpError(503)], unreachable, true);
});

test('shows transient status messages in English and Japanese', () => {
    assert.equal(llmStatusMessage(unreachable, 'en'),
        'BenchLens could not check the AI right now. Open this screen again to retry.');
    assert.equal(llmStatusMessage(unreachable, 'ja'),
        'いま AI の状態を確かめられませんでした。この画面を開き直してもう一度確かめてください。');
    assert.equal(llmStatusMessage(busy, 'en'),
        'The AI is busy right now. Please wait a moment and send it again.');
    assert.equal(llmStatusMessage(busy, 'ja'),
        'いま AI が混み合っています。少し待ってからもう一度送ってください。');
});
