import { llmMessage } from './llmMessages.js';

var messages = {
    upload_too_large: ["The file is too large. Make it smaller and send it again.", "ファイルが大きすぎます。小さくしてから送ってください。"],
    reply_too_large: ["The reply from eLabFTW is too large. Open large files in eLabFTW itself.", "eLabFTW からの返事が大きすぎます。大きなファイルは eLabFTW の画面で開いてください。"],
    reply_unreadable: ["BenchLens could not read the reply from eLabFTW. Tell your administrator.", "eLabFTW からの返事を読めませんでした。管理する人に伝えてください。"],
    relay_busy: ["BenchLens is busy right now. Please wait a moment and try again.", "いま混み合っています。少し待ってからもう一度試してください。"],
    db_busy: ["BenchLens is busy right now. Please wait a moment and try again.", "いま混み合っています。少し待ってからもう一度試してください。"],
    request_too_large: ["The request is too large.", "送る内容が大きすぎます。"],
    upload_stalled: ["The upload stopped partway. Check your connection and send it again.", "送信が途中で止まりました。通信の状態を確かめて、もう一度送ってください。"],
    profile_limit: ["You can keep up to 20 connections. Delete one you do not use, then add this one.", "接続設定は 1 人 20 件までです。使わない物を消してから足してください。"],
    api_key_too_long: ["The API key is too long. Paste only the key created in eLabFTW.", "API キーが長すぎます。eLabFTW で作ったキーだけを貼り付けてください。"]
};

var uploadMessagesWithLimit = [
    "The file is too large (limit {limit} MiB). Make it smaller and send it again.",
    "ファイルが大きすぎます(上限 {limit} MiB)。小さくしてから送ってください。"
];
var replyMessagesWithLimit = [
    "The reply from eLabFTW is too large (limit {limit} MiB). Open large files in eLabFTW itself.",
    "eLabFTW からの返事が大きすぎます(上限 {limit} MiB)。大きなファイルは eLabFTW の画面で開いてください。"
];

export function apiErrorMessage(data, lang) {
    if (Object.prototype.toString.call(data) !== '[object Object]') return null;
    var code = data.code;
    if (typeof code !== 'string') return null;
    var language = lang === 'ja' ? 1 : 0;

    if (code === 'context_too_large' || code === 'timeout') {
        return llmMessage(code, lang, data.args);
    }
    if (code === 'upload_too_large') {
        var limit = data.args?.limit_mib;
        if (Number.isFinite(limit) && limit > 0) {
            return uploadMessagesWithLimit[language].replace('{limit}', Math.trunc(limit));
        }
    }
    if (code === 'reply_too_large') {
        var replyLimit = data.args?.limit_mib;
        if (Number.isInteger(replyLimit) && replyLimit > 0) {
            return replyMessagesWithLimit[language].replace('{limit}', replyLimit);
        }
    }

    return Object.prototype.hasOwnProperty.call(messages, code) ? messages[code][language] : null;
}

export function codedErrorMessage(error, lang) {
    return apiErrorMessage(error?.response?.data, lang);
}
