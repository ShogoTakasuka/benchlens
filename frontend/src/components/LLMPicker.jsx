import React, { useEffect, useRef, useState } from 'react';
import { llmAccountApi as api } from '../api/elabApi';
import { addonButtonStyle } from '../addons/theme';
import { llmAddonLoginMessage, llmMessage, llmModelChoiceMessage, llmResetModelLabel } from '../constants/llmMessages';
import { pollLogin } from '../utils/llmLoginPoll';
import { addonMessage, choiceReason, loginAlertMessage, loginReason } from '../utils/llmLoginReason';
import { modelChoiceState, optionLabel } from '../utils/llmModelChoice';
import { pendingLoginEntry } from '../utils/llmPendingLogin';

var STRINGS = {
    en: {
        title: 'LLM to use for AI', loading: 'Checking LLMs…', none: 'No LLM is available.',
        placeholder: 'Select an LLM', help: 'This LLM is used for all 5 AI features.',
        model: 'Model', modelPlaceholder: 'Select a model', modelDefault: ' (default)',
        modelHelp: 'All 5 AI features use the LLM and model you select here.',
        login: 'Sign in', cancel: 'Cancel', finish: 'Finish sign-in', open: 'Open sign-in page',
        waiting: 'Waiting for sign-in to finish…', cancelled: 'Sign-in was cancelled.',
        claudeCode: 'Code from Claude', chatgptCode: 'One-time code for ChatGPT',
        loginState: {
            logged_in: 'Signed in.'
        }
    },
    ja: {
        title: 'AI に使う LLM', loading: 'LLM を確認中…', none: '使える LLM がありません。',
        placeholder: 'LLM を選択', help: 'ここで選んだ LLM を、AI の働き 5 つすべてで使います',
        model: 'モデル', modelPlaceholder: 'モデルを選択', modelDefault: '(既定)',
        modelHelp: 'ここで選んだ LLM とモデルを、AI の働き 5 つすべてで使います',
        login: 'ログイン', cancel: 'やめる', finish: 'ログインを完了', open: 'ログインページを開く',
        waiting: 'ログインの完了を待っています…', cancelled: 'ログインを取り消しました。',
        claudeCode: 'Claude に表示されたコード', chatgptCode: 'ChatGPT に入力する 1 回限りのコード',
        loginState: {
            logged_in: 'ログイン済みです。'
        }
    }
};

function needsLogin(row) {
    return row.kind === 'claude' || row.kind === 'chatgpt';
}

var LOGIN_TIMEOUT = { claude: 10 * 60 * 1000, chatgpt: 15 * 60 * 1000 };

var helpStyle = { margin: '4px 0 0', fontSize: '10.5px', color: 'var(--color-primary)' };
var reasonStyle = { margin: '4px 0', fontSize: '13px' };
var selectStyle = { width: '100%', boxSizing: 'border-box', marginTop: '5px', padding: '5px 8px', border: '1px solid var(--color-light)', borderRadius: '8px', backgroundColor: 'var(--color-white)', color: 'var(--color-dark)', fontSize: '16px' };

function LLMPicker(props) {
    var lang = props.lang;
    var t = STRINGS[lang] || STRINGS.en;
    var [data, setData] = useState(null);
    var [error, setError] = useState(null);
    var [busy, setBusy] = useState(false);
    var [logins, setLogins] = useState({});
    var [loginError, setLoginError] = useState(null);
    var [cancelled, setCancelled] = useState(null);
    var [loginStates, setLoginStates] = useState({});
    var codeInput = useRef(null);
    var choicesRequest = useRef(0);
    var selectionWrites = useRef(0);
    var stateRequests = useRef(new Map());
    var mounted = useRef(false);

    function refreshLoginState(row, recover = false) {
        var requestedAt = Date.now();
        var request = api.getLLMLoginState(row.id);
        stateRequests.current.set(row.id, request);
        request.then(function (result) {
            if (stateRequests.current.get(row.id) !== request) return;
            var { pending, ...status } = result;
            setLoginStates(function (prev) { return { ...prev, [row.id]: status }; });
            if (recover && pending) {
                setLogins(function (prev) {
                    if (prev[row.id]) return prev;
                    return { ...prev, [row.id]: pendingLoginEntry(row.id, pending, requestedAt + pending.expires_in_ms) };
                });
            }
        }, function () {
            if (stateRequests.current.get(row.id) === request) {
                setLoginStates(function (prev) { return { ...prev, [row.id]: { status: 'unknown' } }; });
            }
        });
    }

    async function refreshChoices({ initial = false } = {}) {
        var request = ++choicesRequest.current;
        var writes = selectionWrites.current;
        try {
            var result = await api.getLLMChoices();
        } catch (err) {
            if (initial && request === choicesRequest.current) setError(err);
            return;
        }
        if (request !== choicesRequest.current) return;
        setData(function (prev) {
            return writes === selectionWrites.current ? result
                : { ...result, selected: prev.selected, models_selected: prev.models_selected };
        });
        if (initial) {
            result.choices.filter(needsLogin).forEach(function (row) { refreshLoginState(row, true); });
        }
        api.getLLMChoices(true).then(function (updated) {
            if (request !== choicesRequest.current) return;
            // The probe may finish after the user saves a different selection.
            setData(function (prev) { return { ...prev, choices: updated.choices, state: updated.state }; });
        }).catch(function () {});
    }

    useEffect(function () {
        mounted.current = true;
        refreshChoices({ initial: true });
        return function () {
            mounted.current = false;
            choicesRequest.current += 1;
            stateRequests.current.clear();
        };
    }, []);

    useEffect(function () {
        if (data) props.onAvailabilityChange(data.choices.some(function (row) { return row.available; }));
    }, [data, props.onAvailabilityChange]);

    async function select(id) {
        setBusy(true);
        setError(null);
        try {
            var result = await api.selectLLM(id);
            if (mounted.current) {
                selectionWrites.current += 1;
                setData(function (prev) { return { ...prev, selected: result.selected }; });
            }
        } catch (err) {
            if (mounted.current) {
                setError(err);
                await refreshChoices();
            }
        } finally {
            if (mounted.current) setBusy(false);
        }
    }

    async function selectModel(row, value) {
        setBusy(true);
        setError(null);
        try {
            var result = await api.selectLLMModel(row.id, value === row.default_model ? null : value);
            if (mounted.current) {
                selectionWrites.current += 1;
                setData(function (prev) {
                    var models = { ...prev.models_selected, [row.id]: result.model };
                    if (result.model === null) delete models[row.id];
                    return { ...prev, models_selected: models };
                });
            }
        } catch (err) {
            if (mounted.current) {
                setError(err);
                await refreshChoices();
            }
        } finally {
            if (mounted.current) setBusy(false);
        }
    }

    function clearLogin(row, handle, result) {
        setLogins(function (prev) {
            if (prev[row.id]?.handle !== handle) return prev;
            var next = { ...prev };
            delete next[row.id];
            return next;
        });
        if (result?.state === 'logged_in') {
            stateRequests.current.delete(row.id);
            setLoginStates(function (prev) {
                return { ...prev, [row.id]: result.login };
            });
        } else {
            refreshLoginState(row);
            if (result?.state === 'cancelled') setCancelled(row.id);
        }
        refreshChoices();
    }

    var waiting = Object.values(logins).find(function (entry) { return entry.phase === 'waiting'; });
    useEffect(function () {
        if (!waiting) return;
        return pollLogin({
            page: document,
            deadline: waiting.deadline,
            getResult: function (signal) { return api.getLLMLoginResult(waiting.handle, signal); },
            onResult: function (result) {
                if (result.state === 'failed') {
                    setLoginError({ id: waiting.id, code: result.code, args: result.args });
                }
                clearLogin(waiting, waiting.handle, result);
            }
        });
    }, [waiting]);

    async function start(row) {
        setBusy(true);
        setCancelled(null);
        setLoginError(null);
        var deadline = Date.now() + LOGIN_TIMEOUT[row.kind];
        try {
            var result = await api.startLLMLogin(row.id);
        } catch (err) {
            if (mounted.current) {
                setLoginError({ id: row.id, code: err.code, args: err.args });
                if (err.code === 'login_in_progress') refreshLoginState(row, true);
                setBusy(false);
            }
            return;
        }
        var entry = pendingLoginEntry(row.id, { ...result, kind: row.kind, phase: 'started' }, deadline);
        if (!mounted.current || !entry.url) {
            api.cancelLLMLogin(result.handle).catch(function () {});
            if (mounted.current) {
                setLoginError({ id: row.id, code: 'login_url_not_found' });
                setBusy(false);
            }
            return;
        }
        setLogins(function (prev) { return { ...prev, [row.id]: entry }; });
        setBusy(false);
    }

    async function end(row, entry, cancel) {
        var handle = entry.handle;
        var code = !cancel && entry.kind === 'claude' ? codeInput.current.value.trim() : undefined;
        setBusy(true);
        setLoginError(null);
        try {
            var request = cancel ? api.cancelLLMLogin(handle) : api.finishLLMLogin(handle, code);
            code = undefined;
            if (codeInput.current) codeInput.current.value = '';
            var result = await request;
            if (!mounted.current) return;
            if (cancel) {
                clearLogin(row, handle, { state: 'cancelled' });
            } else {
                setLogins(function (prev) {
                    return { ...prev, [row.id]: { id: row.id, kind: row.kind, handle: handle,
                        phase: result.state, deadline: entry.deadline } };
                });
            }
        } catch (err) {
            if (mounted.current) {
                setLoginError({ id: row.id, code: err.code, args: err.args });
                if (err.status === 404) {
                    clearLogin(row, handle);
                }
            }
        } finally {
            if (mounted.current) setBusy(false);
        }
    }

    function loginControls(row, statusId) {
        var entry = logins[row.id];
        var showForm = entry?.phase === 'started' && entry.url;
        var error = loginError && loginError.id === row.id ? loginError : null;
        var state = loginStates[row.id];
        var reason = loginReason(state);
        var statusText = reason ? llmAddonLoginMessage(reason, lang, true) || llmMessage(reason, lang)
            : state ? t.loginState[state.status] || llmMessage('login_state_unknown', lang) : t.loading;
        var alertText = loginAlertMessage(error, lang, statusText);
        return (
            <div style={{ marginTop: '6px' }}>
                <p id={statusId} role="status" style={{ margin: '0 0 6px' }}>
                    {statusText}
                </p>
                {entry?.phase === 'waiting' && !error && <p role="status" style={reasonStyle}>{t.waiting}</p>}
                {cancelled === row.id && <p role="status" style={reasonStyle}>{t.cancelled}</p>}
                {alertText && <p role="alert" style={reasonStyle}>{alertText}</p>}
                <button type="button" style={addonButtonStyle} disabled={busy || Object.keys(logins).length > 0} onClick={function () { start(row); }}>{t.login}</button>{' '}
                <button type="button" style={addonButtonStyle} disabled={busy || !entry} onClick={function () { end(row, entry, true); }}>{t.cancel}</button>
                <div hidden={!showForm}>
                    {showForm && <a href={entry.url} target="_blank" rel="noreferrer" className="llm-login-link"
                        style={{ ...addonButtonStyle, display: 'inline-block', textDecoration: 'none' }}>{t.open}</a>}
                    {showForm && entry.kind === 'chatgpt' && <div>
                        <div>{t.chatgptCode}</div>
                        <code style={{ whiteSpace: 'nowrap' }}>{entry.deviceCode}</code>
                    </div>}
                    {showForm && entry.kind === 'claude' && (
                        <label style={{ display: 'block' }}>
                            {t.claudeCode}{' '}
                            <input ref={codeInput} type="password" autoComplete="off" />
                        </label>
                    )}
                    {showForm && <button type="button" style={addonButtonStyle} disabled={busy} onClick={function () { end(row, entry, false); }}>{t.finish}</button>}
                </div>
            </div>
        );
    }

    var rows = data ? data.choices : [];
    var selected = data && data.selected;
    var current = rows.find(function (row) { return selected ? row.id === selected : row.default; });
    var modelChoice = modelChoiceState(current, data?.models_selected);
    var selectionReason = data?.state.code === 'ai_off' ? data.state
        : selected && !current ? { code: 'mouth_not_found' }
            : choiceReason(current?.reason, loginStates[current?.id]);
    var selectionReasonInStatus = selectionReason?.code === 'login_state_unknown' && current && needsLogin(current)
        && loginReason(loginStates[current.id]) === 'login_state_unknown';
    var selectionNotice = current?.notice?.code === 'model_not_listed'
        ? llmMessage(current.notice.code, lang, current.notice.args) : null;
    var value = current && (selected || current.available) ? current.id : '';
    return (
        <section style={{ padding: '8px 10px', backgroundColor: 'var(--color-white)', color: 'var(--color-dark)', border: '2px solid var(--color-light)', borderRadius: '10px' }}>
            <label htmlFor="llm-choice" style={{ display: 'block', fontWeight: '600', fontSize: '13px' }}>{t.title}</label>
            {error && <p role="alert">{addonMessage(error.code, lang, error.args)}</p>}
            {!data && !error && <p role="status">{t.loading}</p>}
            {rows.length > 0 && (
                <select id="llm-choice" value={value} disabled={busy}
                    aria-describedby={[
                        selectionReason && 'llm-choice-reason',
                        selectionNotice && 'llm-choice-notice',
                        'llm-choice-help'
                    ].filter(Boolean).join(' ')}
                    onChange={function (e) { select(e.target.value); }}
                    style={selectStyle}>
                    <option value="" disabled hidden>{t.placeholder}</option>
                    {rows.map(function (row) {
                        return <option key={row.id} value={row.id} disabled={!row.available}>{optionLabel(row, lang, loginStates[row.id])}</option>;
                    })}
                </select>
            )}
            {modelChoice.show && <div style={{ marginTop: '10px' }}>
                <label htmlFor="llm-model" style={{ display: 'block', fontWeight: '600', fontSize: '13px' }}>{t.model}</label>
                <select id="llm-model" value={modelChoice.value} disabled={busy || !current.available}
                    aria-describedby={modelChoice.stale ? 'llm-model-reason llm-choice-help' : 'llm-choice-help'}
                    onChange={function (e) { selectModel(current, e.target.value); }} style={selectStyle}>
                    {modelChoice.stale && <option value="" disabled>{t.modelPlaceholder}</option>}
                    {modelChoice.models.map(function (model) {
                        return <option key={model} value={model}>{model}{model === current.default_model ? t.modelDefault : ''}</option>;
                    })}
                </select>
            </div>}
            {modelChoice.stale && <p role="alert" id="llm-model-reason" style={reasonStyle}>{llmModelChoiceMessage(lang, modelChoice.reset)}</p>}
            {modelChoice.reset &&
                <button type="button" style={addonButtonStyle} disabled={busy || !current.available}
                    onClick={function () { selectModel(current, null); }}>{llmResetModelLabel(lang)}</button>}
            {selectionReason && !selectionReasonInStatus && <p id="llm-choice-reason" style={reasonStyle}>{addonMessage(selectionReason.code, lang, selectionReason.args)}</p>}
            {selectionNotice && <p id="llm-choice-notice" style={{ ...helpStyle, color: '#666' }}>{selectionNotice}</p>}
            {rows.length > 0 && <p id="llm-choice-help" style={helpStyle}>{modelChoice.show ? t.modelHelp : t.help}</p>}
            {data && data.state.code !== 'ai_off' && !rows.some(function (row) { return row.available; }) &&
                <p style={reasonStyle}>{t.none}</p>}
            {rows.filter(needsLogin).map(function (row) {
                return (
                    <div key={row.id} style={{ marginTop: '8px' }}>
                        <strong style={{ fontSize: '13px' }}>{row.label}</strong>
                        {loginControls(row, selectionReasonInStatus && row === current ? 'llm-choice-reason' : undefined)}
                    </div>
                );
            })}
        </section>
    );
}

export default LLMPicker;
