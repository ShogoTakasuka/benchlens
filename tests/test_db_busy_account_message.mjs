import assert from 'node:assert/strict';
import test from 'node:test';
import { accountMessage } from '../frontend/src/api/accounts.js';

test('the busy reply from the database limit reads in both languages on the account screens', () => {
    const body = { code: 'db_busy', detail: 'BenchLens is busy right now. Please wait a moment and try again.', args: {} };
    assert.equal(accountMessage(body, 'ja', ''), 'いま混み合っています。少し待ってからもう一度試してください。');
    assert.equal(accountMessage(body, 'en', ''), 'BenchLens is busy right now. Please wait a moment and try again.');
    assert.equal(accountMessage({ detail: 'Invalid username or password' }, 'ja', ''), 'Invalid username or password');
});
