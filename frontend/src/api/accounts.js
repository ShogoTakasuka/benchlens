import { apiErrorMessage } from '../constants/apiMessages.js';

export function accountMessage(data, lang, fallback) {
    // The login and registration screens show this busy reply in the screen language.
    if (data?.code === 'db_busy') return apiErrorMessage(data, lang) || fallback;
    const detail = data?.detail;
    return (typeof detail === 'string' ? detail : detail?.[lang] || detail?.en) || fallback;
}

export function newPasswordError(password) {
    const length = Array.from(password).length;
    if (length < 12) return 'passwordTooShort';
    if (length > 100) return 'passwordTooManyChars';
    if (new Blob([password]).size > 72) return 'passwordTooManyBytes';
    return null;
}

export function canSelfRegister(config) {
    return config?.self_register === true;
}

export function registrationDestination(result) {
    return result.status === 'pending' ? 'registered_pending' : 'login';
}

export function accountDestination(account) {
    return account.password_setup_required ? 'set_password' : 'vault';
}

export function pendingForAdmin(account) {
    return account?.role === 'admin' ? account.pending_count || 0 : null;
}

export function watchAccount(onUpdate) {
    let stopped = false;
    let checking = false;
    async function check() {
        if (stopped || checking) return;
        checking = true;
        try {
            const response = await fetch('/api/auth/me', { credentials: 'include' });
            if (response.ok) {
                const account = await response.json();
                if (!stopped) onUpdate(account);
            }
        } catch {
            // Leave the current account display in place if refresh fails.
        } finally {
            checking = false;
        }
    }
    const timer = window.setInterval(check, 15000);
    window.addEventListener('focus', check);
    return () => {
        stopped = true;
        window.clearInterval(timer);
        window.removeEventListener('focus', check);
    };
}

export class AccountRequestError extends Error {
    constructor(status, data) {
        super();
        this.status = status;
        this.data = data;
    }
}

export async function manageUsers(path = '', method = 'GET', body) {
    const response = await fetch('/api/admin/users' + path, {
        method,
        credentials: 'include',
        ...(body && { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }),
    });
    if (response.status === 204) return null;
    const data = await response.json().catch(() => null);
    if (!response.ok) throw new AccountRequestError(response.status, data);
    return data;
}
