// Stable llm-mouths codes and BenchLens login messages.
var messages = {
    login_expired: ["The LLM login has expired. Sign in again on the Addons page.", "LLM のログインが切れました。アドオンのページでログインし直してください。"],
    no_login_for_user: ["Sign in on the Addons page to use this LLM.", "この LLM を使うには、アドオンのページでログインしてください。"],
    quota_exceeded: ["The usage limit has been reached.", "使用量の上限に達しました。"],
    commands_busy: ["The AI is busy right now. Please wait a moment and send it again.", "いま AI が混み合っています。少し待ってからもう一度送ってください。"],
    llm_status_unreachable: ["BenchLens could not check the AI right now. Open this screen again to retry.", "いま AI の状態を確かめられませんでした。この画面を開き直してもう一度確かめてください。"],
    timeout: ["The request timed out. Please try again.", "待ち時間の上限に達しました。もう一度試してください。"],
    tool_attempted: ["The reply was discarded because a tool was attempted.", "道具を使おうとしたため、返事を使わずに止めました。"],
    blocked: ["The content was blocked. Please review your input.", "内容が断られました。入力を確かめてください。"],
    images_unsupported: ["This LLM cannot accept images.", "この LLM には画像を渡せません。"],
    config_unknown_key: ["An unknown setting was found. Please check the configuration.", "知らない設定項目があります。設定を確かめてください。"],
    retired_kind: ["This option has been retired. Please update the configuration.", "廃止した口は使えません。設定を直してください。"],
    api_key_rejected: ["This LLM rejected the API key. Ask the administrator to check the key.", "この LLM が API キーを受け付けませんでした。管理者にキーの確認を依頼してください。"],
    structured_unsupported: ["This option does not support the requested response format.", "この口は指定した返事の形に対応していません。"],
    key_env_missing: ["This LLM’s API key environment variable is missing. Ask the administrator to check its configuration.", "この LLM の API キーの環境変数が設定されていません。管理者に設定の確認を依頼してください。"],
    backend_unavailable: ["This LLM is unavailable. Ask the administrator to check its configuration.", "この LLM は使えません。管理者に設定の確認を依頼してください。"],
    user_config_loaded: ["The reply was discarded because personal settings may have been loaded.", "個人の設定を読んだ疑いがあるため、返事を使わずに止めました。"],
    spawn_failed: ["The command could not be started.", "コマンドを起動できませんでした。"],
    bad_response: ["The response format could not be read.", "返事の形式を読み取れませんでした。"],
    backend_error: ["The AI request failed.", "AI の処理に失敗しました。"],
    context_too_large: ["The input is too large. Shorten the text or use fewer images.", "入力の量が多すぎます。文を短くするか、画像を減らしてください。"],
    input_too_large: ["The input is too long. Please shorten the text.", "入力が長すぎます。文を短くしてください。"],
    no_model: ["The model for this LLM is unavailable. Ask the administrator to check the model.", "この LLM のモデルが使えません。管理者にモデルの確認を依頼してください。"],
    no_key: ["This LLM needs an API key. Ask the administrator to check its configuration.", "この LLM には API キーが必要です。管理者に設定の確認を依頼してください。"],
    unreachable: ["This LLM could not be reached. Ask the administrator to check its connection.", "この LLM に接続できません。管理者に接続の確認を依頼してください。"],
    read_failed: ["The response could not be read.", "返事の読み取りに失敗しました。"],
    fake_error: ["The test LLM returned an error.", "試験用の LLM が誤りを返しました。"],
    truncated: ["The response was cut off. Please try again.", "返事が途中で切れました。もう一度試してください。"],
    invalid_timeout: ["Specify a positive, finite timeout in seconds.", "待ち時間は正の有限の秒数で指定してください。"],
    invalid_temperature: ["Specify a positive, finite temperature.", "temperature は正の有限の数で指定してください。"],
    rules_not_delivered: ["Rules cannot be delivered in the required location. Check that the request includes a user message.", "決まり事を決められた場所に渡せません。利用者の発言を含む要求を確認してください。"],
    bad_json: ["The response could not be read as JSON.", "返事を JSON として読み取れませんでした。"],
    images_too_many: ["Too many images.", "画像が多すぎます。"],
    image_too_large: ["The image data is too large.", "画像のデータが大きすぎます。"],
    image_type_unsupported: ["Use PNG, JPEG, GIF, or WebP images.", "画像は PNG、JPEG、GIF、WebP のいずれかの形式にしてください。"],
    image_prepare_failed: ["This browser could not prepare the image. Choose a PNG, JPEG, GIF, or WebP copy and try again.", "このブラウザーでは画像を読み込むか変換することができませんでした。PNG、JPEG、GIF、WebP のいずれかの画像を選んで、もう一度お試しください。"],
    images_required: ["Select at least one image.", "画像を1枚以上選んでください。"],
    account_deleting: ["Account deletion is in progress.", "アカウントを削除しています。"],
    ai_off: ["AI features are turned off.", "AI の働きは切ってあります。"],
    config_invalid: ["Please check the configuration fields and value types.", "設定の項目と値の型を確かめてください。"],
    config_legacy_key: ["Update the old setting.", "古い設定項目を直してください。"],
    config_legacy_env: ["Update the old environment variable.", "古い環境変数を直してください。"],
    config_unknown_kind: ["Unknown option kind. Please check kind.", "知らない種類の口です。kind を確かめてください。"],
    config_legacy_kind: ["Update the old LLM kind.", "古い LLM の種類を直してください。"],
    config_version: ["Set version to 1 in the configuration.", "設定に version: 1 を書いてください。"],
    config_required: ["A required setting is missing.", "必要な設定項目がありません。"],
    config_duplicate_id: ["Option IDs must be unique.", "口の id が重複しています。"],
    config_default: ["Choose a default option from the configured list.", "既定の口を設定の一覧から選んでください。"],
    config_default_override: ["The kind and service of an existing option ID cannot be changed.", "同じ id の口の種類と相手は変えられません。"],
    login_root_missing: ["Set login_root to the login storage directory.", "ログインの置き場を login_root に設定してください。"],
    kind_unimplemented: ["This option kind is not implemented.", "この種類の口は実装されていません。"],
    config_read_failed: ["The configuration file could not be read. Check its JSON and read permissions.", "設定ファイルを読めませんでした。JSON と読み取り権限を確かめてください。"],
    invalid_user_id: ["Use 1–64 lowercase letters, digits, hyphens or underscores for the user ID.", "利用者の id は小文字の英数字と - _ の1〜64文字で指定してください。"],
    login_path_unsafe: ["The login directory cannot be used safely. Please check the configuration.", "ログインの置き場を安全に使えません。設定を確かめてください。"],
    login_state_unknown: ["We could not confirm whether the sign-in worked. Try again, or check the status again in a little while.", "ログインできたかを確かめられませんでした。もう一度試すか、しばらくしてから状態を確かめてください。"],
    login_not_applicable: ["This option does not use account login.", "この口はログインを使いません。"],
    mouth_not_found: ["The selected LLM is no longer listed. Choose an LLM from the list.", "選んだ LLM が一覧にありません。一覧から選び直してください。"],
    model_not_allowed: ["The selected model is not available now. Choose another model.", "選んだモデルは今は使えません。モデルを選び直してください。"],
    not_confirmed: ["The administrator must confirm that this LLM runs with tools and personal settings disabled.", "この LLM でツールと個人設定を無効にできているか、管理者による確認が必要です。"],
    login_failed: ["Sign-in failed. Please try again.", "ログインに失敗しました。もう一度試してください。"],
    login_busy: ["Too many sign-ins are waiting to finish. Try again in a moment.", "ログインの完了待ちが上限に達しました。少し待ってからもう一度試してください。"],
    login_in_progress: ["Sign-in is already in progress.", "ログインの手続きが進んでいます。"],
    login_timeout: ["Sign-in timed out. Please start again.", "ログインの待ち時間が過ぎました。やり直してください。"],
    login_url_not_found: ["The sign-in URL could not be obtained.", "ログイン用の URL を取得できませんでした。"],
    login_user_mismatch: ["The user does not match the user who started sign-in.", "ログインを始めた利用者と一致しません。"],
    login_not_supported: ["This option does not support this sign-in operation.", "この口はこのログイン操作に対応していません。"],
    login_handle_closed: ["This sign-in attempt has ended.", "このログインの手続きは終了しています。"],
    login_code_invalid: ["Please check the sign-in code.", "ログインのコードを確かめてください。"],
    http_: ["The service returned an HTTP error.", "接続先が誤りを返しました。"],
    finish_: ["The response did not finish successfully.", "返事が正常に完了しませんでした。"],
    response_too_large: ["The response exceeded the receive limit.", "応答が受信量の上限を超えました。"],
    model_not_listed: ["The model is missing from the server’s model list. It may still work.", "モデルサーバーの一覧に設定されたモデルが見つかりません。使える場合もあります。"],
    reported_value_dropped: ["A reported value containing a known secret was dropped from the record.", "秘密を含む相手の報告値を記録から除きました。"],
};

// Use the plain message above when a response omits display arguments.
var messagesWithArgs = {
    config_legacy_key: ["Update the old setting {field}. Use {replacement}.", "古い設定項目 {field} を直してください。直し方: {replacement}。"],
    config_legacy_env: ["Update the old environment variable {field}. Use {replacement}.", "古い環境変数 {field} を直してください。修正先は {replacement} です。"],
    config_legacy_kind: ["Update the old LLM kind. Use {replacement}.", "古い LLM の種類を直してください。直し方: {replacement}。"],
    config_required: ["The required setting {field} is missing.", "必要な設定項目 {field} がありません。"],
    model_not_listed: ["The server’s model list does not include {model}. It may still work.", "モデルサーバーの一覧に {model} が見つかりません。使える場合もあります。"],
    reported_value_dropped: ["A reported value containing a known secret was dropped from {field}.", "秘密を含む相手の報告値を {field} から除きました。"],
    response_too_large: ["The response exceeded the receive limit of {limit} bytes.", "応答が受信量の上限 {limit} バイトを超えました。"]
};

var optionReasons = {
    backend_unavailable: ["Check configuration", "設定の確認が必要です"],
    no_login_for_user: ["You have not signed in", "ログインがまだありません"],
    login_expired: ["Sign-in expired", "ログインが切れました"],
    login_state_unknown: ["Sign-in could not be confirmed", "ログインを確かめられませんでした"],
    no_model: ["Model unavailable", "モデルが使えません"],
    no_key: ["API key missing", "API キーがありません"],
    key_env_missing: ["API key variable missing", "API キーの環境変数がありません"],
    api_key_rejected: ["API key rejected", "API キーが受け付けられません"],
    unreachable: ["Cannot connect", "接続できません"],
    not_confirmed: ["Awaiting administrator confirmation", "管理者による動作確認待ち"]
};

var addonLoginMessages = {
    no_login_for_user: {
        status: ["You have not signed in yet.", "ログインがまだありません。"],
        reason: ["You have not signed in yet. Sign in to use this LLM.", "ログインがまだありません。この LLM を使うにはログインしてください。"]
    },
    login_expired: {
        status: ["Your sign-in has expired.", "ログインが切れています。"],
        reason: ["Your sign-in has expired. Sign in again.", "ログインが切れています。ログインし直してください。"]
    }
};

export function llmAddonLoginMessage(code, lang, statusOnly = false) {
    var message = addonLoginMessages[code];
    return message ? message[statusOnly ? 'status' : 'reason'][lang === 'ja' ? 1 : 0] : null;
}

function imageLimitMessage(code, lang, args) {
    if (!Number.isFinite(args?.limit)) return null;
    var ja = lang === 'ja';
    if (code === 'images_too_many') {
        if (!Number.isFinite(args.count)) {
            return ja ? `画像は ${args.limit} 枚まで選べます。` : `Select up to ${args.limit} images.`;
        }
        return ja
            ? `画像が多すぎます（${args.count} 枚、上限 ${args.limit} 枚）。`
            : `Too many images (${args.count}; limit ${args.limit}).`;
    }
    var formatter = new Intl.NumberFormat(ja ? 'ja' : 'en', { maximumFractionDigits: 6 });
    var limit = formatter.format(args.limit / (1024 * 1024));
    if (!Number.isFinite(args.bytes)) {
        return ja ? `画像のデータが上限の ${limit} MiB を超えています。` : `The image data exceeds the ${limit} MiB limit.`;
    }
    var size = formatter.format(args.bytes / (1024 * 1024));
    return ja
        ? `画像のデータが大きすぎます（${size} MiB、上限 ${limit} MiB）。`
        : `The image data is too large (${size} MiB; limit ${limit} MiB).`;
}

export function llmMessage(code, lang, args) {
    var language = lang === 'ja' ? 1 : 0;
    if (code === 'images_too_many' || code === 'image_too_large') {
        return imageLimitMessage(code, lang, args) || messages[code][language];
    }
    if (/^http_\d{3}$/.test(code)) code = 'http_';
    if (/^finish_[a-z_]+$/.test(code)) code = 'finish_';
    if (Object.prototype.hasOwnProperty.call(messagesWithArgs, code)) {
        var template = messagesWithArgs[code][language];
        var formatted = template.replace(/\{([a-z_]+)\}/g, function (placeholder, key) {
            var value = args?.[key];
            return (typeof value === 'string' && value.trim()) || Number.isFinite(value)
                ? String(value) : placeholder;
        });
        if (!/\{[a-z_]+\}/.test(formatted)) return formatted;
    }
    var message = Object.prototype.hasOwnProperty.call(messages, code) ? messages[code] : messages.backend_error;
    return message[language];
}

export function llmOptionReason(reason, lang) {
    var code = reason?.code;
    var short = Object.prototype.hasOwnProperty.call(optionReasons, code) && optionReasons[code];
    return short ? short[lang === 'ja' ? 1 : 0] : llmMessage(code, lang, reason?.args);
}

export function llmResetModelLabel(lang) {
    return lang === 'ja' ? '既定のモデルに戻す' : 'Use the default model';
}

export function llmModelChoiceMessage(lang, reset, work = false) {
    if (reset) {
        var label = llmResetModelLabel(lang);
        return lang === 'ja'
            ? `選んだモデルは今は使えません。${work ? 'アドオンのページで' : ''}「${label}」を押してください。`
            : `The selected model is not available now. Press “${label}”${work ? ' on the Addons page' : ''}.`;
    }
    if (!work) return llmMessage('model_not_allowed', lang);
    return lang === 'ja'
        ? '選んだモデルは今は使えません。アドオンのページで選び直してください。'
        : 'The selected model is not available now. Choose another on the Addons page.';
}

export function llmWorkError(error, lang) {
    if (error.code === 'model_not_allowed') {
        return llmModelChoiceMessage(lang, error.args?.reset_model === true, true);
    }
    var message = llmMessage(error.code, lang, error.args);
    if (error.code !== 'login_expired' && error.code !== 'no_login_for_user' && error.code !== 'account_deleting' &&
        (error.status === 409 || (error.status === 400 && error.code === 'mouth_not_found'))) {
        message += lang === 'ja'
            ? 'アドオンのページで確かめてください。'
            : ' Check the LLM settings on the Addons page.';
    }
    return message;
}

export function llmStatusMessage(status, lang) {
    return llmMessage(status.reason, lang, status.args);
}
