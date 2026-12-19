import assert from 'node:assert/strict';
import { test } from 'node:test';
import { pendingLoginEntry } from '../frontend/src/utils/llmPendingLogin.js';

const attempt = { handle: 'pending-handle', phase: 'started', url: 'https://login.example.test/auth' };

test('recovering a started Claude sign-in restores the form URL and provider', () => {
    assert.deepEqual(pendingLoginEntry('claude-work', { ...attempt, kind: 'claude' }, 2260), {
        id: 'claude-work', ...attempt, kind: 'claude', deadline: 2260
    });
});

test('recovering a started ChatGPT sign-in restores the one-time code', () => {
    assert.deepEqual(pendingLoginEntry('chatgpt-work', { ...attempt, kind: 'chatgpt', code: 'example-code' }, 2260), {
        id: 'chatgpt-work', ...attempt, kind: 'chatgpt', deviceCode: 'example-code', deadline: 2260
    });
});

test('waiting attempts resume polling without a form or one-time code', () => {
    const pending = { ...attempt, phase: 'waiting', kind: 'chatgpt', code: 'example-code' };
    assert.deepEqual(pendingLoginEntry('chatgpt', pending, 2260), {
        id: 'chatgpt', handle: 'pending-handle', kind: 'chatgpt', phase: 'waiting', deadline: 2260
    });
});

test('untrusted or malformed recovery URLs cannot be opened', () => {
    for (const url of ['javascript:void(0)', 'http://login.example.test/', 'bad URL', undefined]) {
        const entry = pendingLoginEntry('chatgpt', { ...attempt, url, kind: 'chatgpt', code: 'example-code' }, 2260);
        assert.equal(entry.handle, attempt.handle);
        assert.equal(entry.url, undefined);
        assert.equal(entry.deviceCode, undefined);
    }
});
