import assert from 'node:assert/strict';
import { test } from 'node:test';
import { llmAddonLoginMessage, llmMessage, llmOptionReason, llmWorkError } from '../frontend/src/constants/llmMessages.js';
import { choiceReason, loginAlertMessage, loginReason } from '../frontend/src/utils/llmLoginReason.js';

test('shows first sign-in or expiry in both picker messages', () => {
    const reportedReason = { code: 'login_expired' };
    for (const state of [
        { status: 'logged_out', exists: true, ever_logged_in: false },
        { status: 'logged_out', exists: true },
        { status: 'logged_out', exists: false, ever_logged_in: true },
        { status: 'missing', exists: false, ever_logged_in: true },
    ]) {
        assert.equal(llmAddonLoginMessage(loginReason(state), 'ja', true), 'ログインがまだありません。');
        assert.equal(llmOptionReason(choiceReason(reportedReason, state), 'ja'), 'ログインがまだありません');
    }

    const expired = { status: 'logged_out', exists: true, ever_logged_in: true };
    assert.equal(llmAddonLoginMessage(loginReason(expired), 'ja', true), 'ログインが切れています。');
    assert.equal(llmOptionReason(choiceReason({ code: 'no_login_for_user' }, expired), 'ja'), 'ログインが切れました');
    assert.equal(loginReason({ status: 'logged_in' }), null);
    assert.equal(choiceReason(reportedReason, undefined).code, 'no_login_for_user');
    const otherReason = { code: 'no_model' };
    assert.equal(choiceReason(otherReason, expired), otherReason);
});

test('shows a short picker reason and one full unconfirmed sign-in message in Japanese and English', () => {
    const result = { state: 'failed', code: 'login_state_unknown', args: {} };
    const status = { status: 'unknown' };
    for (const [lang, short, message] of [
        ['ja', 'ログインを確かめられませんでした', 'ログインできたかを確かめられませんでした。もう一度試すか、しばらくしてから状態を確かめてください。'],
        ['en', 'Sign-in could not be confirmed', 'We could not confirm whether the sign-in worked. Try again, or check the status again in a little while.']
    ]) {
        const statusText = llmMessage(loginReason(status), lang);
        assert.equal(statusText, message);
        assert.equal(llmOptionReason(choiceReason({ code: 'no_login_for_user' }, status), lang), short);
        assert.equal(llmOptionReason(result, lang), short);
        assert.equal(loginAlertMessage(result, lang, statusText), null);
        assert.equal(loginAlertMessage(result, lang, llmMessage('login_expired', lang)), message);
        const otherError = { code: 'login_expired' };
        assert.equal(loginAlertMessage(otherError, lang, statusText), llmAddonLoginMessage(otherError.code, lang));
        assert.doesNotMatch(message, /failed|失敗/i);
    }
});

test('shows the rules delivery error on the work screen in Japanese and English', () => {
    const error = { status: 500, code: 'rules_not_delivered', args: {} };
    assert.equal(llmWorkError(error, 'ja'), '決まり事を決められた場所に渡せません。利用者の発言を含む要求を確認してください。');
    assert.equal(llmWorkError(error, 'en'), 'Rules cannot be delivered in the required location. Check that the request includes a user message.');
});
