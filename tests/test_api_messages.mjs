import assert from 'node:assert/strict';
import { apiErrorMessage, codedErrorMessage } from '../frontend/src/constants/apiMessages.js';
import { llmMessage } from '../frontend/src/constants/llmMessages.js';
import { rethrowBlobError } from '../frontend/src/api/blobErrors.js';

const expectedMessages = {
    upload_too_large: {
        ja: 'ファイルが大きすぎます(上限 100 MiB)。小さくしてから送ってください。',
        en: 'The file is too large (limit 100 MiB). Make it smaller and send it again.'
    },
    reply_too_large: {
        ja: 'eLabFTW からの返事が大きすぎます(上限 100 MiB)。大きなファイルは eLabFTW の画面で開いてください。',
        en: 'The reply from eLabFTW is too large (limit 100 MiB). Open large files in eLabFTW itself.'
    },
    reply_unreadable: {
        ja: 'eLabFTW からの返事を読めませんでした。管理する人に伝えてください。',
        en: 'BenchLens could not read the reply from eLabFTW. Tell your administrator.'
    },
    relay_busy: {
        ja: 'いま混み合っています。少し待ってからもう一度試してください。',
        en: 'BenchLens is busy right now. Please wait a moment and try again.'
    },
    db_busy: {
        ja: 'いま混み合っています。少し待ってからもう一度試してください。',
        en: 'BenchLens is busy right now. Please wait a moment and try again.'
    },
    request_too_large: {
        ja: '送る内容が大きすぎます。',
        en: 'The request is too large.'
    },
    upload_stalled: {
        ja: '送信が途中で止まりました。通信の状態を確かめて、もう一度送ってください。',
        en: 'The upload stopped partway. Check your connection and send it again.'
    },
    profile_limit: {
        ja: '接続設定は 1 人 20 件までです。使わない物を消してから足してください。',
        en: 'You can keep up to 20 connections. Delete one you do not use, then add this one.'
    },
    api_key_too_long: {
        ja: 'API キーが長すぎます。eLabFTW で作ったキーだけを貼り付けてください。',
        en: 'The API key is too long. Paste only the key created in eLabFTW.'
    }
};

for (const [code, messages] of Object.entries(expectedMessages)) {
    const data = { code, args: { limit_mib: 100 }, detail: 'Server message' };
    assert.equal(apiErrorMessage(data, 'ja'), messages.ja, code);
    assert.equal(apiErrorMessage(data, 'en'), messages.en, code);
    assert.equal(apiErrorMessage(data, 'fr'), messages.en, code);
}

const uploadTooLarge = { code: 'upload_too_large' };
for (const lang of ['ja', 'en']) {
    const fractionalLimit = { ...uploadTooLarge, args: { limit_mib: 100.5 } };
    assert.equal(apiErrorMessage(fractionalLimit, lang), expectedMessages.upload_too_large[lang]);

    const plainMessage = lang === 'ja'
        ? 'ファイルが大きすぎます。小さくしてから送ってください。'
        : 'The file is too large. Make it smaller and send it again.';
    for (const args of [undefined, {}, { limit_mib: '100' }, { limit_mib: NaN },
        { limit_mib: Infinity }, { limit_mib: 0 }, { limit_mib: -1 }]) {
        assert.equal(apiErrorMessage({ ...uploadTooLarge, args }, lang), plainMessage);
    }
}

const blob = new Blob([]);
blob.code = 'request_too_large';
for (const data of [{ code: 'unknown', detail: 'Server message' }, { code: 'toString' },
    { detail: 'Server message' }, null, [], 'upload_stalled', new Blob([]), blob]) {
    assert.equal(apiErrorMessage(data, 'ja'), null);
}

for (const code of ['context_too_large', 'timeout']) {
    for (const lang of ['ja', 'en']) {
        const args = {};
        assert.equal(apiErrorMessage({ code, args }, lang), llmMessage(code, lang, args));
    }
}

const error = { response: { data: { code: 'profile_limit' } } };
assert.equal(codedErrorMessage(error, 'ja'), expectedMessages.profile_limit.ja);
assert.equal(codedErrorMessage({}, 'ja'), null);
assert.equal(codedErrorMessage(undefined, 'ja'), null);

for (const lang of ['ja', 'en']) {
    const plain = lang === 'ja'
        ? 'eLabFTW からの返事が大きすぎます。大きなファイルは eLabFTW の画面で開いてください。'
        : 'The reply from eLabFTW is too large. Open large files in eLabFTW itself.';
    for (const limit of [undefined, '100', NaN, Infinity, 0, -1, 100.5]) {
        assert.equal(apiErrorMessage({ code: 'reply_too_large', args: { limit_mib: limit } }, lang), plain);
    }
}

for (const type of ['application/json; charset=utf-8', 'application/problem+json', '']) {
    const failure = new Error('HTTP error');
    const data = { code: 'reply_too_large', args: { limit_mib: 100 } };
    failure.response = { data: new Blob([JSON.stringify(data)], { type }) };
    await assert.rejects(rethrowBlobError(failure), err => err === failure);
    assert.deepEqual(failure.response.data, data);
    assert.equal(codedErrorMessage(failure, 'ja'), expectedMessages.reply_too_large.ja);
}

for (const data of [new Blob(['{"code":'], { type: 'application/json' }),
    new Blob(['{"code":"relay_busy"}'], { type: 'image/png' }), undefined]) {
    const failure = new Error('Transfer failed');
    if (data !== undefined) failure.response = { data };
    await assert.rejects(rethrowBlobError(failure), err => err === failure);
    assert.equal(failure.response?.data, data);
}
