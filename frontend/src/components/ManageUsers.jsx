import React, { useEffect, useState } from 'react';
import { accountMessage, manageUsers } from '../api/accounts';

const panelStyle = {
    border: '1px solid var(--color-light)',
    borderRadius: 8,
    padding: 15,
    marginBottom: 15,
    backgroundColor: 'var(--color-white)',
};
const rowStyle = { borderTop: '1px solid var(--color-light)', padding: '10px 0' };
const metaStyle = { color: 'var(--color-primary)', fontSize: '0.8rem' };
const actionsStyle = { display: 'flex', flexWrap: 'wrap', gap: 8, marginTop: 6 };
const actionButtonStyle = { width: 'auto', padding: '10px 12px' };

export default function ManageUsers({ t, lang, currentUserId, onBack, btnPrimary, btnSecondary, inStyle }) {
    const [list, setList] = useState(null);
    const [username, setUsername] = useState('');
    const [confirmation, setConfirmation] = useState(null);
    const [issued, setIssued] = useState(null);
    const [working, setWorking] = useState(false);
    const [failure, setFailure] = useState(null);

    useEffect(() => {
        let live = true;
        manageUsers().then(
            data => { if (live) setList(data); },
            error => { if (live) setFailure(error); },
        );
        return () => { live = false; };
    }, []);

    const apply = async (path, body) => {
        setWorking(true);
        setConfirmation(null);
        setFailure(null);
        setIssued(null);
        try {
            const result = await manageUsers(path, 'POST', body);
            if (result?.passphrase) setIssued({ ...result, reissued: !body });
            if (body) setUsername('');
            setList(await manageUsers());
        } catch (error) {
            setFailure(error);
        } finally {
            setWorking(false);
        }
    };

    const button = (label, onClick, primary = false) => (
        <button type="button" disabled={working} onClick={onClick}
            style={{ ...(primary ? btnPrimary : btnSecondary), ...actionButtonStyle, fontSize: btnSecondary.fontSize }}>
            {label}
        </button>
    );

    const confirmAction = (user, action) => setConfirmation({ id: user.id, action });
    const confirmationText = {
        reject: t.confirmReject,
        disable: t.confirmDisable,
        'reset-password': t.confirmResetPassword,
    };
    const renderConfirmation = user => confirmation?.id === user.id && (
        <div role="group" aria-label={t.confirm} style={{ marginTop: 8 }}>
            <div>{confirmationText[confirmation.action](user.username)}</div>
            <div style={actionsStyle}>
                {button(t.confirm, () => apply('/' + user.id + '/' + confirmation.action), true)}
                {button(t.cancel, () => setConfirmation(null))}
            </div>
        </div>
    );

    const accountLine = user => (
        <strong style={{ overflowWrap: 'anywhere' }}>{user.username}</strong>
    );
    const date = value => new Date(value + 'Z').toLocaleDateString(lang === 'ja' ? 'ja-JP' : 'en', {
        month: 'numeric', day: 'numeric',
    });
    const pending = list?.users.filter(user => user.status === 'pending');
    const users = list?.users.filter(user => user.status !== 'pending');
    const isActiveAdmin = user => user.role === 'admin' && user.status === 'active' &&
        !user.password_setup_required && !user.password_reset_pending;
    const activeAdmins = users?.filter(isActiveAdmin).length;
    const renderPassphrase = () => (
        <div role="status" style={{ borderTop: '1px solid var(--color-light)', paddingTop: 10, marginTop: 10 }}>
            <strong>{t.issuedPassphrase(issued.user.username)}</strong>
            <p><code style={{ overflowWrap: 'anywhere', userSelect: 'all' }}>{issued.passphrase}</code></p>
            <p style={metaStyle}>{t.passphraseExpiry}</p>
            <button onClick={() => setIssued(null)} style={btnSecondary}>{t.done}</button>
        </div>
    );

    return (
        <div className="auth-container" style={{ padding: '44px 20px 20px', maxWidth: 600, margin: '0 auto' }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, marginBottom: 15 }}>
                <h2 style={{ margin: 0 }}>{t.manageUsers}</h2>
                <button onClick={onBack} style={btnSecondary}>{t.back}</button>
            </div>

            {failure && <p role="alert" style={{ color: 'var(--color-danger)' }}>{accountMessage(failure.data, lang, t.errManageUsers)}</p>}
            {!list && !failure && <p role="status">{t.loading}</p>}
            {list && <>
                <section style={panelStyle} aria-labelledby="pending-users-heading">
                    <h3 id="pending-users-heading" style={{ margin: '0 0 8px' }}>{t.pending} ({pending.length})</h3>
                    {list.pending_limit_reached && <p role="status">{t.pendingLimitReached}</p>}
                    {pending.map(user => (
                        <div key={user.id} style={rowStyle}>
                            {accountLine(user)}{' '}
                            {user.created_at && <span style={metaStyle}>{t.registeredOn(date(user.created_at))}</span>}
                            <div style={actionsStyle}>
                                {button(t.approve, () => apply('/' + user.id + '/approve'), true)}
                                {button(t.reject, () => confirmAction(user, 'reject'))}
                            </div>
                            {renderConfirmation(user)}
                        </div>
                    ))}
                </section>

                <section style={panelStyle} aria-labelledby="users-heading">
                    <h3 id="users-heading" style={{ margin: '0 0 8px' }}>{t.users} ({users.length})</h3>
                    {users.map(user => (
                        <div key={user.id} style={rowStyle}>
                            {accountLine(user)}{' '}
                            <span style={metaStyle}>{t[user.role]} · {t[user.status]}</span>
                            <div style={actionsStyle}>
                                {user.status === 'disabled' ? button(t.enable, () => apply('/' + user.id + '/enable')) : (
                                    (!isActiveAdmin(user) || activeAdmins > 1) && <>
                                        {!user.password_setup_required && button(
                                            user.role === 'admin' ? t.makeUser : t.makeAdmin,
                                            () => apply('/' + user.id + (user.role === 'admin' ? '/make-user' : '/make-admin')),
                                        )}
                                        {!user.password_reset_pending && button(t.disable, () => confirmAction(user, 'disable'))}
                                        {user.password_setup_required && !user.password_reset_pending && button(t.reissuePassphrase, () => apply('/' + user.id + '/passphrase'))}
                                    </>
                                )}
                                {user.status === 'active' && user.id !== currentUserId &&
                                    (!user.password_setup_required || user.password_reset_pending) &&
                                    button(t.resetPassword, () => confirmAction(user, 'reset-password'))}
                            </div>
                            {renderConfirmation(user)}
                            {issued?.reissued && issued.user.id === user.id && renderPassphrase()}
                        </div>
                    ))}
                </section>

                {list.admins_create_users && (
                    <section style={panelStyle} aria-labelledby="create-user-heading">
                        <h3 id="create-user-heading" style={{ margin: '0 0 8px' }}>{t.createUser}</h3>
                        <form onSubmit={event => { event.preventDefault(); apply('', { username }); }}>
                            <label htmlFor="managed-username">{t.username}</label>
                            <input id="managed-username" type="text" value={username} onChange={event => setUsername(event.target.value)}
                                required minLength={3} maxLength={50} style={inStyle} />
                            <button type="submit" disabled={working} style={btnPrimary}>{t.createUserButton}</button>
                        </form>
                        <p style={{ ...metaStyle, marginBottom: 0 }}>{t.passphraseHelp}</p>
                        {issued && !issued.reissued && renderPassphrase()}
                    </section>
                )}
            </>}
        </div>
    );
}
