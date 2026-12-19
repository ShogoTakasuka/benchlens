import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import {
    accountDestination, accountMessage, canSelfRegister, manageUsers, newPasswordError, pendingForAdmin,
    registrationDestination, watchAccount,
} from '../frontend/src/api/accounts.js';

const appSource = readFileSync(new URL('../frontend/src/App.jsx', import.meta.url), 'utf8');
const authSource = readFileSync(new URL('../frontend/src/components/Auth.jsx', import.meta.url), 'utf8');

test('A28 Manage Users shows the pending cap status in both languages', () => {
    const manageSource = readFileSync(new URL('../frontend/src/components/ManageUsers.jsx', import.meta.url), 'utf8');
    assert.match(manageSource, /list\.pending_limit_reached && <p role="status">\{t\.pendingLimitReached\}/);
    assert.match(authSource, /The pending registration limit has been reached\./);
    assert.match(authSource, /確認待ちの登録が上限に達しました。/);
});

test('A29 all new-password forms describe and validate characters and UTF-8 bytes', () => {
    assert.equal(newPasswordError('x'.repeat(11)), 'passwordTooShort');
    assert.equal(newPasswordError('🔬'.repeat(11)), 'passwordTooShort');
    assert.equal(newPasswordError('🔬'.repeat(12)), null);
    assert.equal(newPasswordError('あ'.repeat(24)), null);
    assert.equal(newPasswordError('あ'.repeat(25)), 'passwordTooManyBytes');
    assert.equal(newPasswordError('x'.repeat(101)), 'passwordTooManyChars');
    assert.equal((authSource.match(/minLength=\{12\} maxLength=\{100\}/g) || []).length, 3);
    assert.match(authSource, /Use 12–100 characters and at most 72 UTF-8 bytes\./);
    assert.match(authSource, /12〜100文字、UTF-8 で72バイト以内にしてください。/);
});

test('A02 Create Account is gated by the public registration setting', () => {
    assert.equal(canSelfRegister({ self_register: false }), false);
    assert.equal(canSelfRegister({ self_register: true }), true);
    assert.equal(canSelfRegister(null), false);
});

test('A06 A07 pending registration takes the notice path instead of auto-login', () => {
    assert.equal(registrationDestination({ status: 'pending' }), 'registered_pending');
    assert.equal(registrationDestination({ status: 'active' }), 'login');
});

test('A06 first-profile fields only render for immediate approval', () => {
    const profileFields = authSource.match(/config\?\.registration_pending === false && <>([\s\S]*?)<\/>/);
    assert.ok(profileFields);
    for (const field of ['profileName', 'serverUrl', 'apiKey']) {
        assert.ok(profileFields[1].includes('value={' + field + '}'));
    }
});

test('Only Profiles and Manage Users refresh the account without changing views', () => {
    assert.doesNotMatch(appSource, /watchAccount|\/api\/auth\/me/);
    assert.match(authSource, /if \(view !== 'vault' && view !== 'manage_users'\) return;\s+return watchAccount\(setUser\);/);
    assert.match(authSource, /if \(view === 'manage_users'\) \{\s+return <ManageUsers/);
});

test('Pending badge refresh ignores expired sessions and stops after navigation', async t => {
    let poll, focus;
    const responses = [
        { ok: true, status: 200, json: async () => ({ role: 'admin', pending_count: 2 }) },
        { ok: false, status: 503 },
        { ok: false, status: 401 },
    ];
    t.mock.method(globalThis, 'fetch', async (path, options) => {
        assert.equal(path, '/api/auth/me');
        assert.equal(options.credentials, 'include');
        return responses.shift();
    });
    globalThis.window = {
        setInterval(callback, delay) {
            assert.equal(delay, 15000);
            poll = callback;
            return 1;
        },
        clearInterval(id) { assert.equal(id, 1); },
        addEventListener(event, callback) { assert.equal(event, 'focus'); focus = callback; },
        removeEventListener(event, callback) { assert.equal(event, 'focus'); assert.equal(callback, focus); },
    };
    try {
        const changes = [];
        const stop = watchAccount(account => changes.push(account));
        await poll();
        await poll();
        await focus();
        stop();
        await poll();
        assert.deepEqual(changes, [{ role: 'admin', pending_count: 2 }]);
        assert.equal(globalThis.fetch.mock.callCount(), 3);
    } finally {
        delete globalThis.window;
    }
});

test('Account edits use the chosen language and preserve the pending badge', () => {
    const update = authSource.slice(authSource.indexOf('const handleUpdateAccount'), authSource.indexOf('const handleDeleteAccount'));
    assert.match(update, /accountMessage\(data, lang, t\.errUpdateAccount\)/);
    assert.match(authSource, /errUpdateAccount: 'Could not update the account\.'/);
    assert.match(authSource, /errUpdateAccount: 'アカウントを更新できませんでした。'/);
    assert.match(update, /setUser\(account => \(\{ \.\.\.account, \.\.\.updatedUser \}\)\)/);
});

test('A19 renders server refusal text in the chosen language', () => {
    const reason = { detail: { code: 'last_admin', en: 'At least one active administrator must remain.', ja: '使える管理する人を少なくとも1人残してください。' } };
    assert.equal(accountMessage(reason, 'ja', ''), reason.detail.ja);
    assert.equal(accountMessage(reason, 'en', ''), reason.detail.en);
    assert.equal(accountMessage({ detail: 'Invalid username or password' }, 'en', ''), 'Invalid username or password');
    assert.equal(accountMessage({ detail: [] }, 'ja', 'ログインできませんでした。'), 'ログインできませんでした。');
});

test('A13 limited sessions open password setup, full sessions open Profiles', () => {
    assert.equal(accountDestination({ password_setup_required: true }), 'set_password');
    assert.equal(accountDestination({ password_setup_required: false }), 'vault');
});

test('A13 management client only receives a passphrase from the issuing request', async t => {
    const requests = [];
    t.mock.method(globalThis, 'fetch', async (path, options) => {
        requests.push([path, options.method, options.body]);
        const issued = options.method === 'POST';
        return {
            ok: true,
            status: issued ? 201 : 200,
            json: async () => issued ? { user: { id: 8 }, passphrase: 'test-only' } : { users: [{ id: 8 }] },
        };
    });
    assert.equal((await manageUsers('', 'POST', { username: 'newuser' })).passphrase, 'test-only');
    assert.deepEqual(await manageUsers(), { users: [{ id: 8 }] });
    assert.deepEqual(requests, [
        ['/api/admin/users', 'POST', '{"username":"newuser"}'],
        ['/api/admin/users', 'GET', undefined],
    ]);
});

test('A10 only administrators receive a badge count and a management entry', () => {
    assert.equal(pendingForAdmin({ role: 'admin', pending_count: 3 }), 3);
    assert.equal(pendingForAdmin({ role: 'admin' }), 0);
    assert.equal(pendingForAdmin({ role: 'user', pending_count: 3 }), null);
    assert.equal(pendingForAdmin(null), null);
});

test('A20 password reset is confirmed inline and excluded for the current user', () => {
    const manageSource = readFileSync(new URL('../frontend/src/components/ManageUsers.jsx', import.meta.url), 'utf8');
    assert.match(manageSource, /user\.id !== currentUserId/);
    assert.match(manageSource, /confirmAction\(user, 'reset-password'\)/);
    assert.match(manageSource, /'reset-password': t\.confirmResetPassword/);
    assert.match(authSource, /enter their eLabFTW connection details and sign in to the LLMs again/);
    assert.match(authSource, /eLabFTW の接続情報を入れ直し、LLM にもう一度ログイン/);
});

test('Manage Users counts only active administrators who can sign in with a password', () => {
    const manageSource = readFileSync(new URL('../frontend/src/components/ManageUsers.jsx', import.meta.url), 'utf8');
    assert.match(manageSource, /const isActiveAdmin = user => user.role === 'admin' && user.status === 'active' &&\s+!user.password_setup_required && !user.password_reset_pending/);
    assert.match(manageSource, /filter\(isActiveAdmin\)/);
    assert.match(manageSource, /!isActiveAdmin\(user\) \|\| activeAdmins > 1/);
});

test('A26 first administrator notice is conditional and bilingual', () => {
    assert.match(authSource, /config\?\.first_registration && <p role="status">\{t\.firstAdministrator\}/);
    assert.match(authSource, /The first person to register becomes the administrator\./);
    assert.match(authSource, /最初に登録した人が、管理する人になります。/);
});
