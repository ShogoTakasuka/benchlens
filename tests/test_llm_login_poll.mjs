import assert from 'node:assert/strict';
import { test } from 'node:test';
import { pollLogin } from '../frontend/src/utils/llmLoginPoll.js';

function setup(getResult, deadline = 20000, hidden = false) {
    let now = 0;
    let nextId = 0;
    const timers = new Map();
    const page = new EventTarget();
    page.hidden = hidden;
    const calls = [];
    const results = [];
    const stop = pollLogin({
        page, deadline,
        getResult(signal) {
            calls.push({ time: now, signal });
            return getResult();
        },
        onResult(result) { results.push(result); },
        clock: {
            Date: { now: () => now },
            setTimeout(callback, delay) {
                const id = ++nextId;
                timers.set(id, { callback, at: now + delay });
                return id;
            },
            clearTimeout(id) { timers.delete(id); }
        }
    });
    return {
        calls, results, stop,
        show(visible) {
            page.hidden = !visible;
            page.dispatchEvent(new Event('visibilitychange'));
        },
        async advance(ms) {
            await Promise.resolve();
            const until = now + ms;
            while (timers.size) {
                const [id, timer] = [...timers].sort((a, b) => a[1].at - b[1].at)[0];
                if (timer.at > until) break;
                now = timer.at;
                timers.delete(id);
                timer.callback();
                await Promise.resolve();
            }
            now = until;
        }
    };
}

const waiting = { state: 'waiting' };
const terminal = [
    { state: 'logged_in', mouth_id: 'claude', login: { exists: true, status: 'logged_in' } },
    { state: 'failed', code: 'login_expired', args: {} },
    { state: 'cancelled' }
];

for (const finalResult of terminal) {
    test(`polls every two seconds until ${finalResult.state}`, async () => {
        const replies = [waiting, waiting, finalResult];
        const poll = setup(async () => replies.shift());
        await poll.advance(3999);
        assert.deepEqual(poll.calls.map(call => call.time), [0, 2000]);
        assert.deepEqual(poll.results, []);
        await poll.advance(1);
        assert.deepEqual(poll.results, [finalResult]);
        poll.show(false);
        poll.show(true);
        await poll.advance(20000);
        assert.deepEqual(poll.calls.map(call => call.time), [0, 2000, 4000]);
        assert.deepEqual(poll.results, [finalResult]);
    });
}

test('pauses while hidden and resumes immediately, then at two-second intervals', async () => {
    const poll = setup(async () => waiting, 20000, true);
    await poll.advance(3000);
    assert.equal(poll.calls.length, 0);
    poll.show(true);
    assert.equal(poll.calls.length, 1);
    await poll.advance(1000);
    poll.show(false);
    await poll.advance(5000);
    assert.equal(poll.calls.length, 1);
    poll.show(true);
    assert.equal(poll.calls.length, 2);
    await poll.advance(1999);
    assert.equal(poll.calls.length, 2);
    await poll.advance(1);
    assert.deepEqual(poll.calls.map(call => call.time), [3000, 9000, 11000]);
    poll.stop();
});

test('aborts an in-flight request when hidden and ignores its response', async () => {
    let resolveHiddenRequest;
    const replies = [
        new Promise(resolve => { resolveHiddenRequest = resolve; }),
        Promise.resolve(waiting)
    ];
    const poll = setup(() => replies.shift());
    await poll.advance(0);
    poll.show(false);
    assert.equal(poll.calls[0].signal.aborted, true);
    poll.show(true);
    assert.equal(poll.calls.length, 2);
    resolveHiddenRequest(terminal[0]);
    await Promise.resolve();
    assert.deepEqual(poll.results, []);
    poll.stop();
});

test('stops with an unconfirmed sign-in after the final check window', async () => {
    const timeout = { state: 'failed', code: 'login_state_unknown', args: {} };
    for (const hidden of [false, true]) {
        const poll = setup(() => new Promise(() => {}), 1500);
        await poll.advance(0);
        if (hidden) poll.show(false);
        await poll.advance(11499);
        assert.deepEqual(poll.results, []);
        await poll.advance(1);
        assert.deepEqual(poll.results, [timeout]);
        assert.equal(poll.calls[0].signal.aborted, true);
        poll.show(true);
        await poll.advance(4000);
        assert.equal(poll.calls.length, 1);
    }
});

test('accepts the final status check after the original deadline', async () => {
    const unknown = { state: 'failed', code: 'login_state_unknown', args: {} };
    for (const finalResult of [terminal[0], unknown]) {
        const replies = [waiting, finalResult];
        const poll = setup(async () => replies.shift(), 1500);
        await poll.advance(1499);
        assert.deepEqual(poll.results, []);
        await poll.advance(501);
        assert.deepEqual(poll.calls.map(call => call.time), [0, 2000]);
        assert.deepEqual(poll.results, [finalResult]);
    }
});

for (const mouth of ['claude', 'chatgpt']) {
    test(`passes only logged_in to the picker after waiting for ${mouth}`, async () => {
        const loggedIn = {
            state: 'logged_in',
            mouth_id: mouth,
            login: { exists: true, status: 'logged_in' },
        };
        const replies = [waiting, loggedIn];
        const poll = setup(async () => replies.shift());
        await poll.advance(1999);
        assert.deepEqual(poll.results, []);
        await poll.advance(2001);
        assert.deepEqual(poll.results, [loggedIn]);
    });
}
