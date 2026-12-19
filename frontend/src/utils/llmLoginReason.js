import { llmAddonLoginMessage, llmMessage } from '../constants/llmMessages.js';

export function addonMessage(code, lang, args) {
    return llmAddonLoginMessage(code, lang) || llmMessage(code, lang, args);
}

export function loginAlertMessage(error, lang, statusText) {
    if (!error) return null;
    const message = addonMessage(error.code, lang, error.args);
    return message === statusText ? null : message;
}

export function loginReason(state) {
    if (state?.status === 'unknown') return 'login_state_unknown';
    if (state?.status === 'missing') return 'no_login_for_user';
    if (state?.status === 'logged_out') {
        return state.exists && state.ever_logged_in === true ? 'login_expired' : 'no_login_for_user';
    }
    return null;
}

export function choiceReason(reason, state) {
    if (reason?.code === 'no_login_for_user' || reason?.code === 'login_expired') {
        return { code: loginReason(state) || 'no_login_for_user' };
    }
    return reason;
}
