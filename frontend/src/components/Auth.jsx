/**
 * Auth Component - Server-Side Authentication
 * 
 * Provides user authentication via server-side session management.
 * No credentials are stored in localStorage - only session cookies.
 * 
 */

import React, { useState, useEffect } from 'react';
import ManageUsers from './ManageUsers';
import { accountDestination, accountMessage, canSelfRegister, newPasswordError, pendingForAdmin, registrationDestination, watchAccount } from '../api/accounts';
import { useLang } from '../constants/lang';
import { apiErrorMessage } from '../constants/apiMessages';
import { proxyBaseFor } from '../utils/proxyBase';
import { clearUploadCache } from '../utils/lazyImages';

var STRINGS = {
    en: {
        loginOnly: 'Please log in.',
        registeredPending: 'Registered. Waiting for an administrator to approve your account. You can log in after approval.',
        manageUsers: 'Manage Users',
        pending: 'Pending',
        pendingLimitReached: 'The pending registration limit has been reached. Self-registration resumes when the pending count drops below the limit.',
        users: 'Users',
        admin: 'Administrator',
        user: 'User',
        active: 'Active',
        disabled: 'Disabled',
        approve: 'Approve',
        reject: 'Reject',
        makeAdmin: 'Make admin',
        makeUser: 'Make user',
        disable: 'Disable',
        enable: 'Enable',
        createUser: 'Create user',
        createUserButton: 'Create',
        reissuePassphrase: 'Reissue passphrase',
        resetPassword: 'Reset password',
        firstAdministrator: 'The first person to register becomes the administrator.',
        passphraseHelp: 'Creating a user shows a one-time passphrase valid for 24 hours. Give it to the user so they can set a password at first login.',
        passphraseExpiry: 'This passphrase is shown only here and expires in 24 hours. Give it to the user.',
        done: 'Done',
        confirm: 'Confirm',
        setPassword: 'Set your password',
        newPassword: 'New Password',
        newPasswordHint: 'Use 12–100 characters and at most 72 UTF-8 bytes.',
        passwordTooShort: 'Use at least 12 characters.',
        passwordTooManyChars: 'Use at most 100 characters.',
        passwordTooManyBytes: 'Use at most 72 UTF-8 bytes.',
        errSetPassword: 'Could not set the password.',
        errManageUsers: 'Could not manage users.',
        errRegistration: 'Registration failed.',
        errLogin: 'Login failed.',
        errDeleteAccount: 'Could not delete the account.',
        registeredOn: (date) => `Registered ${date}`,
        issuedPassphrase: (name) => `One-time passphrase for ${name}`,
        confirmReject: (name) => `Reject and delete the registration for ${name}?`,
        confirmDisable: (name) => `Disable ${name} and sign them out?`,
        confirmResetPassword: (name) => `Reset the password for ${name} and sign them out everywhere? They will need to enter their eLabFTW connection details and sign in to the LLMs again.`,
        loading: 'Loading...',
        appTitle: 'BenchLens',
        introSubtitle: 'Please login or create an account.',
        login: 'Login',
        createAccount: 'Create Account',
        back: 'Back',
        username: 'Username',
        password: 'Password',
        loggingIn: 'Logging in...',
        firstProfileHeading: 'First Profile (Optional)',
        profileName: 'Profile Name',
        profileNamePlaceholderMyLab: 'My Lab',
        profileNamePlaceholderSubLab: 'e.g. Sub Lab',
        serverUrlPlaceholder: 'https://demo.elabftw.net',
        serverUrl: 'Server URL',
        apiKey: 'API Key',
        creating: 'Creating...',
        profiles: 'Profiles',
        userLabel: function (name) { return 'User: ' + name; },
        logout: 'Logout',
        addNewProfileButton: '+ Add New Profile',
        connecting: 'Connecting...',
        connect: 'Connect',
        deleteButton: 'Delete',
        noProfiles: 'No profiles yet. Add one to get started.',
        editAccount: 'Edit Account',
        addNewProfileHeading: 'Add New Profile',
        cancel: 'Cancel',
        adding: 'Adding...',
        addProfile: 'Add Profile',
        newUsernameOptional: 'New Username (optional)',
        newPasswordOptional: 'New Password (optional)',
        newPasswordPlaceholder: 'Leave blank to keep current',
        currentPasswordRequired: 'Current Password (required)',
        updating: 'Updating...',
        updateAccount: 'Update Account',
        dangerZone: 'Danger Zone',
        deleteAccount: 'Delete Account',
        deleteAccountHint: 'Enter your current password above to enable delete',
        // Errors and alerts
        errServerUrlApiKeyRequired: 'Server URL and API Key are required',
        errCurrentPasswordRequired: 'Current password is required',
        errUpdateAccount: 'Could not update the account.',
        errPasswordRequiredToDelete: 'Password is required to delete account',
        errFailedToDeleteProfile: 'Failed to delete profile',
        errAccountCreatedUseLogin: 'Your account was created; once the setting is fixed, use Login (not Create Account) and add the profile from the Profiles screen.',
        errProfileCreateFailed: function (why) { return 'Account created, but the first profile could not be saved (' + why + '). Add it from the Profiles screen.'; },
        errCookieNotStored: 'Logged in, but the browser did not keep the session cookie. This happens when the app is served over plain HTTP from a non-localhost address while SESSION_COOKIE_SECURE=true. Ask the administrator to serve it over HTTPS or set SESSION_COOKIE_SECURE=false.',
        connectionFailed: function (msg) { return 'Connection failed: ' + msg; },
        confirmDeleteProfile: 'Delete this profile?',
        confirmDeleteAccount: 'Are you sure you want to delete your account? This cannot be undone.',
        alertAccountUpdated: 'Account updated successfully!',
        alertAccountDeleted: 'Account deleted successfully'
    },
    ja: {
        loginOnly: 'ログインしてください。',
        registeredPending: '登録しました。管理する人の確認を待っています。確認されるとログインできます。',
        manageUsers: '利用者の管理',
        pending: '確認待ち',
        pendingLimitReached: '確認待ちの登録が上限に達しました。確認待ちの件数が上限を下回ると、自分での登録を再開できます。',
        users: '利用者',
        admin: '管理する人',
        user: '利用者',
        active: '使える',
        disabled: '使えなくした',
        approve: '確認する',
        reject: '断る',
        makeAdmin: '管理する人にする',
        makeUser: '利用者に戻す',
        disable: '使えなくする',
        enable: '使えるように戻す',
        createUser: '利用者を作る',
        createUserButton: '作る',
        reissuePassphrase: '合言葉を出し直す',
        resetPassword: 'パスワードを再設定する',
        firstAdministrator: '最初に登録した人が、管理する人になります。',
        passphraseHelp: '作ると1回限りの合言葉が出ます（24時間で切れます）。本人に伝えてください。本人は最初のログインで自分のパスワードを決めます。',
        passphraseExpiry: 'この合言葉が表示されるのはここだけです。24時間で切れます。本人に伝えてください。',
        done: '完了',
        confirm: '確定',
        setPassword: '自分のパスワードを設定',
        newPassword: '新しいパスワード',
        newPasswordHint: '12〜100文字、UTF-8 で72バイト以内にしてください。',
        passwordTooShort: '12文字以上にしてください。',
        passwordTooManyChars: '100文字以内にしてください。',
        passwordTooManyBytes: 'UTF-8 で72バイト以内にしてください。',
        errSetPassword: 'パスワードを設定できませんでした。',
        errManageUsers: '利用者の管理ができませんでした。',
        errRegistration: '登録できませんでした。',
        errLogin: 'ログインできませんでした。',
        errDeleteAccount: 'アカウントを削除できませんでした。',
        registeredOn: (date) => `${date} 登録`,
        issuedPassphrase: (name) => `${name} の1回限りの合言葉`,
        confirmReject: (name) => `${name} の登録を断って削除しますか？`,
        confirmDisable: (name) => `${name} を使えなくしてログアウトさせますか？`,
        confirmResetPassword: (name) => `${name} のパスワードを取り消し、すべての端末からログアウトさせますか？ 本人は eLabFTW の接続情報を入れ直し、LLM にもう一度ログインする必要があります。`,
        loading: '読み込み中...',
        appTitle: 'BenchLens',
        introSubtitle: 'ログインするか、アカウントを作成してください。',
        login: 'ログイン',
        createAccount: 'アカウント作成',
        back: '戻る',
        username: 'ユーザー名',
        password: 'パスワード',
        loggingIn: 'ログイン中...',
        firstProfileHeading: '最初のプロファイル（任意）',
        profileName: 'プロファイル名',
        profileNamePlaceholderMyLab: 'My Lab',
        profileNamePlaceholderSubLab: '例: Sub Lab',
        serverUrlPlaceholder: 'https://demo.elabftw.net',
        serverUrl: 'サーバー URL',
        apiKey: 'API キー',
        creating: '作成中...',
        profiles: 'プロファイル',
        userLabel: function (name) { return 'ユーザー: ' + name; },
        logout: 'ログアウト',
        addNewProfileButton: '+ 新しいプロファイルを追加',
        connecting: '接続中...',
        connect: '接続',
        deleteButton: '削除',
        noProfiles: 'プロファイルがまだありません。追加して始めましょう。',
        editAccount: 'アカウント編集',
        addNewProfileHeading: '新しいプロファイルを追加',
        cancel: 'キャンセル',
        adding: '追加中...',
        addProfile: 'プロファイルを追加',
        newUsernameOptional: '新しいユーザー名（任意）',
        newPasswordOptional: '新しいパスワード（任意）',
        newPasswordPlaceholder: '変更しない場合は空欄のまま',
        currentPasswordRequired: '現在のパスワード（必須）',
        updating: '更新中...',
        updateAccount: 'アカウントを更新',
        dangerZone: '危険な操作',
        deleteAccount: 'アカウント削除',
        deleteAccountHint: '削除を有効にするには上に現在のパスワードを入力してください',
        // Errors and alerts
        errServerUrlApiKeyRequired: 'サーバー URL と API キーは必須です',
        errCurrentPasswordRequired: '現在のパスワードは必須です',
        errUpdateAccount: 'アカウントを更新できませんでした。',
        errPasswordRequiredToDelete: 'アカウントを削除するにはパスワードが必要です',
        errFailedToDeleteProfile: 'プロファイルの削除に失敗しました',
        errAccountCreatedUseLogin: 'アカウント自体は作成されています。設定修正後は「アカウント作成」ではなく「ログイン」から入り、プロファイル画面で追加してください。',
        errProfileCreateFailed: function (why) { return 'アカウントは作成されましたが、最初のプロファイルを保存できませんでした(' + why + ')。プロファイル画面から追加してください。'; },
        errCookieNotStored: 'ログインは成功しましたが、ブラウザがセッション Cookie を保持しませんでした。localhost 以外から HTTP で接続し、かつ SESSION_COOKIE_SECURE=true の場合に起こります。管理者に HTTPS 化または SESSION_COOKIE_SECURE=false の設定を依頼してください。',
        connectionFailed: function (msg) { return '接続に失敗しました: ' + msg; },
        confirmDeleteProfile: 'このプロファイルを削除しますか？',
        confirmDeleteAccount: '本当にアカウントを削除しますか？この操作は取り消せません。',
        alertAccountUpdated: 'アカウントを更新しました。',
        alertAccountDeleted: 'アカウントを削除しました'
    }
};

/**
 * Normalise a user-typed eLabFTW server URL: trim, drop trailing slash and
 * common page paths, and default to https:// when no scheme was given, so
 * that the stored server_url always has an origin the proxy can match.
 */
function normalizeServerUrl(raw) {
    var u = (raw || '').trim().replace(/\/(register|login|experiments|index)\.php.*$/, '').replace(/\/$/, '');
    if (u && !/^https?:\/\//i.test(u)) u = 'https://' + u;
    return u;
}

export default function Auth({ onLogin }) {
    var lang = useLang();
    var t = STRINGS[lang] || STRINGS.en;
    const [view, setView] = useState('loading');
    const [user, setUser] = useState(null);
    const [profiles, setProfiles] = useState([]);
    const [error, setError] = useState(null);
    const [loading, setLoading] = useState(false);
    // Preset eLabFTW servers offered as one-tap choices (from GET /api/config).
    // Empty when none are configured, in which case only the URL input shows.
    const [config, setConfig] = useState(null);
    const presetServers = config?.preset_servers || [];
    const selfRegister = canSelfRegister(config);
    const pendingCount = pendingForAdmin(user);

    // Form inputs
    const [username, setUsername] = useState('');
    const [password, setPassword] = useState('');
    const [profileName, setProfileName] = useState('');
    const [serverUrl, setServerUrl] = useState('');
    const [apiKey, setApiKey] = useState('');

    // Edit account inputs
    const [newUsername, setNewUsername] = useState('');
    const [newPassword, setNewPassword] = useState('');
    const [currentPassword, setCurrentPassword] = useState('');


    // Check session on mount
    useEffect(() => {
        checkSession();
    }, []);

    // Refresh registration status when opening the form.
    const loadConfig = () => fetch('/api/config')
        .then(res => (res.ok ? res.json() : null))
        .then(setConfig)
        .catch(() => setConfig(null));

    useEffect(() => { loadConfig(); }, []);

    useEffect(() => {
        if (view !== 'vault' && view !== 'manage_users') return;
        return watchAccount(setUser);
    }, [view]);

    const clearSession = () => {
        clearUploadCache();
        setUser(null);
        setProfiles([]);
        setUsername('');
        setPassword('');
        setNewPassword('');
        setCurrentPassword('');
        setApiKey('');
        setError(null);
        setView('intro');
    };

    const enterAccount = async account => {
        const destination = accountDestination(account);
        setUser(account);
        if (destination === 'vault') await loadProfiles();
        setView(destination);
    };

    // --- API Calls ---

    const checkSession = async () => {
        try {
            const res = await fetch('/api/auth/me', { credentials: 'include' });
            if (res.ok) {
                await enterAccount(await res.json());
            } else {
                setView('intro');
            }
        } catch (err) {
            console.error('Session check failed:', err);
            setView('intro');
        }
    };

    const loadProfiles = async () => {
        try {
            const res = await fetch('/api/profiles', { credentials: 'include' });
            if (res.ok) {
                const data = await res.json();
                setProfiles(data);
            }
        } catch (err) {
            console.error('Failed to load profiles:', err);
        }
    };

    const handleRegister = async (e) => {
        e.preventDefault();
        const passwordError = newPasswordError(password);
        if (passwordError) {
            setError(t[passwordError]);
            return;
        }
        setError(null);
        setLoading(true);

        try {
            // Register
            const registerRes = await fetch('/api/auth/register', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ username, password }),
                credentials: 'include'
            });

            if (!registerRes.ok) {
                const data = await registerRes.json();
                throw new Error(accountMessage(data, lang, t.errRegistration));
            }

            const registration = await registerRes.json();
            const destination = registrationDestination(registration);
            if (destination === 'registered_pending') {
                setUsername('');
                setPassword('');
                setProfileName('');
                setServerUrl('');
                setApiKey('');
                setView(destination);
                return;
            }

            // Auto-login after immediate approval
            const loginRes = await fetch('/api/auth/login', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ username, password }),
                credentials: 'include'
            });

            if (!loginRes.ok) {
                throw new Error(accountMessage(await loginRes.json(), lang, t.errLogin));
            }

            // Same check as the Login form: if the browser discarded the
            // Secure cookie (plain HTTP from a non-localhost address), stop
            // here with a clear message instead of silently dropping the
            // profile the user just typed.
            const meRes = await fetch('/api/auth/me', { credentials: 'include' });
            if (!meRes.ok) {
                // The account was created a moment ago; tell the user so the
                // retry (after the admin fixes the cookie setting) goes to
                // Login instead of failing with "username already exists".
                throw new Error(t.errCookieNotStored + ' ' + t.errAccountCreatedUseLogin);
            }
            setUser(await meRes.json());

            // If profile info provided, create first profile
            if (config?.registration_pending === false && serverUrl && apiKey) {
                const profRes = await fetch('/api/profiles', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        name: profileName || 'Default Profile',
                        server_url: normalizeServerUrl(serverUrl),
                        api_key: apiKey
                    }),
                    credentials: 'include'
                });
                if (!profRes.ok) {
                    const d = await profRes.json().catch(function () { return {}; });
                    const reason = apiErrorMessage(d, lang) || (typeof d.detail === 'string' ? d.detail : profRes.status);
                    throw new Error(t.errProfileCreateFailed(reason));
                }
                await loadProfiles();
            }

            // Clear form
            setUsername('');
            setPassword('');
            setProfileName('');
            setServerUrl('');
            setApiKey('');
            setView('vault');

        } catch (err) {
            setError(err.message);
        } finally {
            setLoading(false);
        }
    };

    const handleLogin = async (e) => {
        e.preventDefault();
        setError(null);
        setLoading(true);

        try {
            const res = await fetch('/api/auth/login', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ username, password }),
                credentials: 'include'
            });

            if (!res.ok) {
                const data = await res.json();
                throw new Error(accountMessage(data, lang, t.errLogin));
            }

            // Verify the browser actually kept the session cookie. Over plain
            // HTTP from a non-loopback address a Secure cookie is silently
            // discarded, in which case login "succeeds" but every later call
            // would 401. Surface that as a clear error instead.
            const meRes = await fetch('/api/auth/me', { credentials: 'include' });
            if (!meRes.ok) {
                throw new Error(t.errCookieNotStored);
            }

            setPassword('');
            await enterAccount(await meRes.json());

        } catch (err) {
            setError(err.message);
        } finally {
            setLoading(false);
        }
    };

    const handleLogout = async () => {
        try {
            await fetch('/api/auth/logout', {
                method: 'POST',
                credentials: 'include'
            });
        } catch (err) {
            console.error('Logout error:', err);
        }
        clearSession();
    };

    const handleAddProfile = async (e) => {
        e.preventDefault();
        setError(null);

        if (!serverUrl || !apiKey) {
            setError(t.errServerUrlApiKeyRequired);
            return;
        }

        setLoading(true);
        try {
            const res = await fetch('/api/profiles', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    name: profileName || `Profile ${profiles.length + 1}`,
                    server_url: normalizeServerUrl(serverUrl),
                    api_key: apiKey
                }),
                credentials: 'include'
            });

            if (!res.ok) {
                const data = await res.json().catch(function () { return {}; });
                throw new Error(apiErrorMessage(data, lang) || (typeof data.detail === 'string' && data.detail) || 'Failed to add profile');
            }

            await loadProfiles();
            setProfileName('');
            setServerUrl('');
            setApiKey('');
            setView('vault');

        } catch (err) {
            setError(err.message);
        } finally {
            setLoading(false);
        }
    };

    const handleDeleteProfile = async (id) => {
        if (!window.confirm(t.confirmDeleteProfile)) return;

        try {
            await fetch(`/api/profiles/${id}`, {
                method: 'DELETE',
                credentials: 'include'
            });
            await loadProfiles();
        } catch (err) {
            setError(t.errFailedToDeleteProfile);
        }
    };

    const handleConnect = async (profile) => {
        setLoading(true);
        setError(null);

        try {
            // Mark the profile as this session's active connection. The API key
            // stays on the server: the proxy attaches it per request from the
            // session, so nothing credential-like ever reaches the browser.
            const res = await fetch(`/api/profiles/${profile.id}/connect`, {
                method: 'POST',
                credentials: 'include'
            });
            if (!res.ok) {
                throw new Error('Failed to connect profile');
            }

            await onLogin(proxyBaseFor(profile.server_url));

        } catch (err) {
            console.error('Connection error:', err);
            setError(t.connectionFailed(err.message));
            setLoading(false);
        }
    };

    const handleUpdateAccount = async (e) => {
        e.preventDefault();
        const passwordError = newPassword && newPasswordError(newPassword);
        if (passwordError) {
            setError(t[passwordError]);
            return;
        }
        setError(null);
        setLoading(true);

        if (!currentPassword) {
            setError(t.errCurrentPasswordRequired);
            setLoading(false);
            return;
        }

        try {
            const res = await fetch('/api/auth/me', {
                method: 'PATCH',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    username: newUsername || undefined,
                    password: newPassword || undefined,
                    current_password: currentPassword
                }),
                credentials: 'include'
            });

            if (!res.ok) {
                const data = await res.json().catch(() => null);
                throw new Error(accountMessage(data, lang, t.errUpdateAccount));
            }

            const updatedUser = await res.json();
            setUser(account => ({ ...account, ...updatedUser }));
            setNewUsername('');
            setNewPassword('');
            setCurrentPassword('');
            setView('vault');
            alert(t.alertAccountUpdated);

        } catch (err) {
            setError(err.message);
        } finally {
            setLoading(false);
        }
    };

    const handleDeleteAccount = async () => {
        if (!currentPassword) {
            setError(t.errPasswordRequiredToDelete);
            return;
        }

        if (!window.confirm(t.confirmDeleteAccount)) {
            return;
        }

        setLoading(true);
        try {
            const res = await fetch('/api/auth/me', {
                method: 'DELETE',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ password: currentPassword }),
                credentials: 'include'
            });

            if (!res.ok) {
                const data = await res.json();
                throw new Error(accountMessage(data, lang, t.errDeleteAccount));
            }

            clearSession();
            alert(t.alertAccountDeleted);

        } catch (err) {
            setError(err.message);
        } finally {
            setLoading(false);
        }
    };

    const handleInitialPassword = async event => {
        event.preventDefault();
        const passwordError = newPasswordError(newPassword);
        if (passwordError) {
            setError(t[passwordError]);
            return;
        }
        setError(null);
        setLoading(true);
        try {
            const res = await fetch('/api/auth/password', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ password: newPassword }),
                credentials: 'include',
            });
            if (res.status === 401) {
                clearSession();
                return;
            }
            const data = await res.json();
            if (!res.ok) throw new Error(accountMessage(data, lang, t.errSetPassword));
            setNewPassword('');
            await enterAccount(data);
        } catch (err) {
            setError(err.message);
        } finally {
            setLoading(false);
        }
    };

    // --- Helpers ---
    // One-tap buttons for the preset servers from /api/config. Renders nothing
    // when no presets are configured, leaving only the free-form URL input.
    const renderPresetButtons = () => {
        if (!presetServers.length) return null;
        return (
            <div style={{ marginBottom: '10px', display: 'flex', gap: '10px', flexWrap: 'wrap' }}>
                {presetServers.map((s, i) => (
                    <button key={i} type="button" onClick={() => setServerUrl(s.url)} style={btnSecondary}>
                        {s.name}
                    </button>
                ))}
            </div>
        );
    };

    // --- Render ---

    if (view === 'loading') {
        return <div style={{ padding: 20, textAlign: 'center' }}>{t.loading}</div>;
    }

    // INTRO (Not logged in)
    if (view === 'intro') {
        return (
            <div className="auth-container" style={{ padding: '44px 20px 20px', maxWidth: '400px', margin: '0 auto', textAlign: 'center' }}>
                <h2 style={{ color: 'var(--color-dark)', marginBottom: '2px' }}>{t.appTitle}</h2>
                <div style={{ fontSize: '0.85rem', color: 'var(--color-light)', marginBottom: '10px' }}>for eLabFTW</div>
                <p style={{ marginBottom: 30, fontSize: '0.9rem', color: 'var(--color-primary)' }}>
                    {selfRegister ? t.introSubtitle : t.loginOnly}
                </p>
                <div style={{ display: 'flex', flexDirection: 'column', gap: 15 }}>
                    <button onClick={() => { setView('login'); setError(null); }} style={btnPrimary}>
                        {t.login}
                    </button>
                    {selfRegister && (
                        <button onClick={async () => { await loadConfig(); setView('register'); setError(null); }} style={btnSecondary}>
                            {t.createAccount}
                        </button>
                    )}
                </div>
            </div>
        );
    }

    // LOGIN
    if (view === 'login') {
        return (
            <div className="auth-container" style={{ padding: '44px 20px 20px', maxWidth: '400px', margin: '0 auto', textAlign: 'inherit' }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 20 }}>
                    <h2>{t.login}</h2>
                    <button onClick={() => setView('intro')} style={btnSecondary}>{t.back}</button>
                </div>
                <form onSubmit={handleLogin}>
                    <div style={{ marginBottom: '15px' }}>
                        <label style={{ display: 'block', fontWeight: 'bold' }}>{t.username}</label>
                        <input type="text" value={username} onChange={e => setUsername(e.target.value)} required style={inStyle} autoFocus />
                    </div>
                    <div style={{ marginBottom: '15px' }}>
                        <label style={{ display: 'block', fontWeight: 'bold' }}>{t.password}</label>
                        <input type="password" value={password} onChange={e => setPassword(e.target.value)} required style={inStyle} />
                    </div>
                    {error && <div style={{ color: 'red', marginBottom: '10px' }}>{error}</div>}
                    <button type="submit" disabled={loading} style={btnPrimary}>
                        {loading ? t.loggingIn : t.login}
                    </button>
                </form>
            </div>
        );
    }

    if (view === 'registered_pending') {
        return (
            <div className="auth-container" style={{ padding: '44px 20px 20px', maxWidth: 400, margin: '0 auto' }}>
                <h2>{t.createAccount}</h2>
                <p role="status" style={{ border: '1px solid #a6501d', borderRadius: 8, padding: 12 }}>{t.registeredPending}</p>
                <button onClick={() => setView('login')} style={btnPrimary}>{t.login}</button>
            </div>
        );
    }

    if (view === 'set_password') {
        return (
            <div className="auth-container" style={{ padding: '44px 20px 20px', maxWidth: 400, margin: '0 auto' }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8 }}>
                    <h2>{t.setPassword}</h2>
                    <button onClick={handleLogout} style={{ ...btnSecondary, whiteSpace: 'nowrap', flexShrink: 0 }}>{t.logout}</button>
                </div>
                <form onSubmit={handleInitialPassword}>
                    <label htmlFor="initial-password">{t.newPassword}</label>
                    <input id="initial-password" type="password" autoComplete="new-password" value={newPassword}
                        onChange={event => setNewPassword(event.target.value)} minLength={12} maxLength={100}
                        aria-describedby="new-password-hint" required style={inStyle} />
                    <small id="new-password-hint">{t.newPasswordHint}</small>
                    {error && <p role="alert" style={{ color: 'var(--color-danger)' }}>{error}</p>}
                    <button type="submit" disabled={loading} style={btnPrimary}>{loading ? t.updating : t.setPassword}</button>
                </form>
            </div>
        );
    }

    if (view === 'manage_users') {
        return <ManageUsers t={t} lang={lang} currentUserId={user?.id} btnPrimary={btnPrimary} btnSecondary={btnSecondary} inStyle={inStyle}
            onBack={checkSession} />;
    }

    // REGISTER
    if (view === 'register') {
        return (
            <div className="auth-container" style={{ padding: '44px 20px 20px', maxWidth: '400px', margin: '0 auto', textAlign: 'inherit' }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                    <h2>{t.createAccount}</h2>
                    <button onClick={() => setView('intro')} style={{ ...btnSecondary, padding: '4px 8px' }}>{t.back}</button>
                </div>
                {config?.first_registration && <p role="status">{t.firstAdministrator}</p>}
                <form onSubmit={handleRegister}>
                    <div style={{ marginBottom: '15px' }}>
                        <label style={{ display: 'block', fontWeight: 'bold' }}>{t.username}</label>
                        <input type="text" value={username} onChange={e => setUsername(e.target.value)} required style={inStyle} />
                    </div>
                    <div style={{ marginBottom: '15px' }}>
                        <label htmlFor="register-password" style={{ display: 'block', fontWeight: 'bold' }}>{t.password}</label>
                        <input id="register-password" type="password" autoComplete="new-password" value={password}
                            onChange={e => setPassword(e.target.value)} minLength={12} maxLength={100}
                            aria-describedby="new-password-hint" required style={inStyle} />
                        <small id="new-password-hint">{t.newPasswordHint}</small>
                    </div>

                    {config?.registration_pending === false && <>
                        <hr style={{ margin: '20px 0' }} />
                        <h3>{t.firstProfileHeading}</h3>

                        <div style={{ marginBottom: '15px' }}>
                            <label style={{ display: 'block', fontWeight: 'bold' }}>{t.profileName}</label>
                            <input type="text" value={profileName} onChange={e => setProfileName(e.target.value)} placeholder={t.profileNamePlaceholderMyLab} style={inStyle} />
                        </div>

                        {renderPresetButtons()}

                        <div style={{ marginBottom: '15px' }}>
                            <label style={{ display: 'block', fontWeight: 'bold' }}>{t.serverUrl}</label>
                            <input type="text" value={serverUrl} onChange={e => setServerUrl(e.target.value)} placeholder={t.serverUrlPlaceholder} style={inStyle} />
                        </div>
                        <div style={{ marginBottom: '15px' }}>
                            <label style={{ display: 'block', fontWeight: 'bold' }}>{t.apiKey}</label>
                            <input type="password" value={apiKey} onChange={e => setApiKey(e.target.value)} style={inStyle} />
                        </div>
                    </>}

                    {error && <div style={{ color: 'red', marginBottom: '10px' }}>{error}</div>}

                    <button type="submit" disabled={loading} style={btnPrimary}>
                        {loading ? t.creating : t.createAccount}
                    </button>
                </form>
            </div>
        );
    }

    // VAULT (Profile list)
    if (view === 'vault' && user) {
        return (
            <div className="auth-container" style={{ padding: '44px 20px 20px', maxWidth: '600px', margin: '0 auto', textAlign: 'inherit' }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 20 }}>
                    <div>
                        <h2 style={{ margin: 0 }}>{t.profiles}</h2>
                        <span style={{ fontSize: '0.8rem', color: 'var(--color-primary)' }}>{t.userLabel(user.username)}</span>
                    </div>
                    <button onClick={handleLogout} style={{ ...btnSecondary, fontSize: '0.9rem' }}>{t.logout}</button>
                </div>

                <button onClick={() => {
                    setProfileName(''); setServerUrl(''); setApiKey(''); setError(null); setView('add_profile');
                }} style={{ ...btnSecondary, width: '100%', marginBottom: 20, padding: 10 }}>{t.addNewProfileButton}</button>

                {profiles.map(p => (
                    <div key={p.id} style={{ border: '1px solid var(--color-light)', borderRadius: 8, padding: 15, marginBottom: 15, backgroundColor: 'var(--color-white)' }}>
                        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start' }}>
                            <div>
                                <h3 style={{ marginTop: 0, marginBottom: 5, color: 'var(--color-dark)' }}>{p.name}</h3>
                                <div style={{ fontSize: '0.8rem', color: 'var(--color-primary)', marginBottom: 10, wordBreak: 'break-all' }}>{p.server_url}</div>
                            </div>
                        </div>
                        <div style={{ display: 'flex', gap: 10 }}>
                            <button onClick={() => handleConnect(p)} disabled={loading} style={{ ...btnPrimary, flex: 1 }}>
                                {loading ? t.connecting : t.connect}
                            </button>
                            <button onClick={() => handleDeleteProfile(p.id)} style={{ ...btnSecondary, backgroundColor: 'var(--color-danger)' }}>
                                {t.deleteButton}
                            </button>
                        </div>
                    </div>
                ))}

                {profiles.length === 0 && <p style={{ textAlign: 'center', color: 'var(--color-primary)' }}>{t.noProfiles}</p>}

                {error && <div style={{ color: 'red', marginTop: '10px' }}>{error}</div>}

                <hr style={{ margin: '30px 0', border: 'none', borderTop: '1px solid #ddd' }} />

                <div style={{ display: 'flex', justifyContent: 'center', gap: 8 }}>
                    <button onClick={() => {
                        setNewUsername('');
                        setNewPassword('');
                        setCurrentPassword('');
                        setError(null);
                        setView('edit_account');
                    }} style={{
                        ...btnSecondary,
                        ...(pendingCount !== null && { ...accountActionStyle, flexShrink: 0, whiteSpace: 'nowrap' }),
                        backgroundColor: '#888',
                    }}>
                        {t.editAccount}
                    </button>
                    {pendingCount !== null && (
                        <button onClick={() => setView('manage_users')} style={{
                            ...btnSecondary, ...accountActionStyle, display: 'flex', flexWrap: 'wrap',
                            alignItems: 'center', justifyContent: 'center', columnGap: 6,
                        }}>
                            {t.manageUsers}
                            {pendingCount > 0 && (
                                <span style={{ whiteSpace: 'nowrap', padding: '1px 7px', borderRadius: 99, backgroundColor: '#a6501d', color: '#fff', fontSize: '0.75rem' }}>
                                    {t.pending} {pendingCount}
                                </span>
                            )}
                        </button>
                    )}
                </div>
            </div>
        );
    }

    // ADD PROFILE
    if (view === 'add_profile') {
        return (
            <div className="auth-container" style={{ padding: '44px 20px 20px', maxWidth: '400px', margin: '0 auto', textAlign: 'inherit' }}>
                <h2>{t.addNewProfileHeading}</h2>
                <form onSubmit={handleAddProfile}>
                    <div style={{ marginBottom: '15px' }}>
                        <label style={{ display: 'block', fontWeight: 'bold' }}>{t.profileName}</label>
                        <input type="text" value={profileName} onChange={e => setProfileName(e.target.value)} placeholder={t.profileNamePlaceholderSubLab} style={inStyle} />
                    </div>

                    {renderPresetButtons()}

                    <div style={{ marginBottom: '15px' }}>
                        <label style={{ display: 'block', fontWeight: 'bold' }}>{t.serverUrl}</label>
                        <input type="text" value={serverUrl} onChange={e => setServerUrl(e.target.value)} required placeholder={t.serverUrlPlaceholder} style={inStyle} />
                    </div>
                    <div style={{ marginBottom: '15px' }}>
                        <label style={{ display: 'block', fontWeight: 'bold' }}>{t.apiKey}</label>
                        <input type="password" value={apiKey} onChange={e => setApiKey(e.target.value)} required style={inStyle} />
                    </div>

                    {error && <div style={{ color: 'red', marginBottom: '10px' }}>{error}</div>}

                    <div style={{ display: 'flex', gap: 10 }}>
                        <button type="button" onClick={() => { setView('vault'); setError(null); }} style={{ ...btnSecondary, flex: 1 }}>{t.cancel}</button>
                        <button type="submit" disabled={loading} style={{ ...btnPrimary, flex: 1 }}>
                            {loading ? t.adding : t.addProfile}
                        </button>
                    </div>
                </form>
            </div>
        );
    }

    // EDIT ACCOUNT
    if (view === 'edit_account' && user) {
        return (
            <div className="auth-container" style={{ padding: '44px 20px 20px', maxWidth: '400px', margin: '0 auto', textAlign: 'inherit' }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 20 }}>
                    <h2>{t.editAccount}</h2>
                    <button onClick={() => { setView('vault'); setError(null); }} style={btnSecondary}>{t.back}</button>
                </div>
                <form onSubmit={handleUpdateAccount}>
                    <div style={{ marginBottom: '15px' }}>
                        <label style={{ display: 'block', fontWeight: 'bold' }}>{t.newUsernameOptional}</label>
                        <input type="text" value={newUsername} onChange={e => setNewUsername(e.target.value)}
                            placeholder={user.username} style={inStyle} />
                    </div>
                    <div style={{ marginBottom: '15px' }}>
                        <label htmlFor="edit-new-password" style={{ display: 'block', fontWeight: 'bold' }}>{t.newPasswordOptional}</label>
                        <input id="edit-new-password" type="password" autoComplete="new-password" value={newPassword}
                            onChange={e => setNewPassword(e.target.value)} minLength={12} maxLength={100} aria-describedby="new-password-hint"
                            placeholder={t.newPasswordPlaceholder} style={inStyle} />
                        <small id="new-password-hint">{t.newPasswordHint}</small>
                    </div>
                    <hr style={{ margin: '20px 0' }} />
                    <div style={{ marginBottom: '15px' }}>
                        <label style={{ display: 'block', fontWeight: 'bold', color: 'var(--color-danger)' }}>{t.currentPasswordRequired}</label>
                        <input type="password" value={currentPassword} onChange={e => setCurrentPassword(e.target.value)}
                            required style={inStyle} />
                    </div>

                    {error && <div style={{ color: 'red', marginBottom: '10px' }}>{error}</div>}

                    <button type="submit" disabled={loading} style={btnPrimary}>
                        {loading ? t.updating : t.updateAccount}
                    </button>
                </form>

                <hr style={{ margin: '30px 0', border: 'none', borderTop: '1px solid #ddd' }} />

                <div style={{ textAlign: 'center' }}>
                    <p style={{ fontSize: '0.9rem', color: '#666', marginBottom: 10 }}>{t.dangerZone}</p>
                    <button
                        onClick={handleDeleteAccount}
                        disabled={loading || !currentPassword}
                        style={{ ...btnSecondary, backgroundColor: 'var(--color-danger)', opacity: currentPassword ? 1 : 0.5 }}>
                        {t.deleteAccount}
                    </button>
                    <p style={{ fontSize: '0.75rem', color: '#999', marginTop: 5 }}>
                        {t.deleteAccountHint}
                    </p>
                </div>
            </div>
        );
    }

    return null;
}

// Styles
const inStyle = { width: '100%', padding: '12px', fontSize: '16px', borderRadius: 8, border: '2px solid var(--color-light)', boxSizing: 'border-box', backgroundColor: 'var(--color-white)', color: 'var(--color-dark)' };
const btnPrimary = { width: '100%', padding: '14px', fontSize: '16px', backgroundColor: 'var(--color-primary)', color: '#fff', border: 'none', borderRadius: 8, cursor: 'pointer', fontWeight: '600' };
const btnSecondary = { padding: '10px 16px', fontSize: '0.9rem', backgroundColor: 'var(--color-light)', color: '#fff', border: 'none', borderRadius: 8, cursor: 'pointer', fontWeight: '500' };
const accountActionStyle = { flex: '0 1 auto', minWidth: 0, padding: '10px 8px' };
