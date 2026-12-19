/**
 * AddonsPage
 *
 * Manage the addons registered in the build: list them, enable/disable which
 * ones appear in the workspace, and explain how to add a new one. This is a
 * management page for compile-time addons, not a runtime installer.
 *
 * @module AddonsPage
 */

import React, { useState } from 'react';
import { useLang } from '../constants/lang';
import { getAddons } from '../addons/registry';
import { isAddonEnabled, setAddonEnabled } from '../addons/prefs';
import '../addons/builtin';
import LLMPicker from './LLMPicker';

var STRINGS = {
    en: {
        title: 'Addons',
        subtitle: 'Enable or disable the feature panels shown in the experiment workspace.',
        enabled: 'Enabled',
        sourceNotice: 'BenchLens is free software (AGPL-3.0). Source code:',
        none: 'No addons registered.',
        howToTitle: 'Add your own addon',
        howToBody: 'Addons are code. To add one: write a React component that accepts the addon context props, then call registerAddon({ id, label, Component }) in src/addons/builtin.js and rebuild. See src/addons/README.md for the full guide and a minimal example.',
        back: '← Back'
    },
    ja: {
        title: 'アドオン',
        subtitle: 'ワークスペースに表示する機能パネルの有効/無効を切り替えます。',
        enabled: '有効',
        sourceNotice: 'BenchLens は自由ソフトウェア(AGPL-3.0)です。ソースコード:',
        none: '登録されたアドオンはありません。',
        howToTitle: '自分でアドオンを追加する',
        howToBody: 'アドオンはコードです。追加するには、アドオン共通コンテキストpropsを受け取るReactコンポーネントを書き、src/addons/builtin.js で registerAddon({ id, label, Component }) を呼んで再ビルドします。詳しい手順と最小サンプルは src/addons/README.md を参照してください。',
        back: '← 戻る'
    }
};

function AddonsPage(props) {
    var lang = useLang();
    var t = STRINGS[lang] || STRINGS.en;
    var tickState = useState(0);
    var tick = tickState[0];
    var setTick = tickState[1];

    var [llmEnabled, setLlmEnabled] = useState(false);

    var addons = getAddons().filter(function (a) { return !a.requiresLLM || llmEnabled; });

    function toggle(id) {
        setAddonEnabled(id, !isAddonEnabled(id));
        setTick(tick + 1); // force re-render
    }

    return (
        <div style={{ padding: '20px', maxWidth: '700px', margin: '0 auto' }}>
            <button
                onClick={props.onBack}
                style={{ marginBottom: '20px', padding: '12px 24px', backgroundColor: 'var(--color-primary)', color: 'white', border: 'none', borderRadius: '8px', cursor: 'pointer', fontSize: '16px', fontWeight: '600' }}
            >
                {t.back}
            </button>

            <h2 style={{ color: 'var(--color-dark)', marginBottom: '6px' }}>{t.title}</h2>
            <p style={{ color: 'var(--color-primary)', fontSize: '14px', marginTop: 0 }}>{t.subtitle}</p>

            <LLMPicker lang={lang} onAvailabilityChange={setLlmEnabled} />

            {addons.length === 0 ? (
                <p style={{ color: 'var(--color-light)', fontStyle: 'italic' }}>{t.none}</p>
            ) : (
                <div style={{ display: 'flex', flexDirection: 'column', gap: '10px', marginTop: '12px' }}>
                    {addons.map(function (addon) {
                        var on = isAddonEnabled(addon.id);
                        return (
                            <div key={addon.id} style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', padding: '12px 15px', backgroundColor: 'var(--color-white)', borderRadius: '10px', border: '2px solid var(--color-light)' }}>
                                <div>
                                    <div style={{ fontWeight: '600', color: 'var(--color-dark)' }}>{addon.label[lang] || addon.label.en}</div>
                                    <div style={{ fontSize: '11px', color: 'var(--color-light)' }}>id: {addon.id}</div>
                                </div>
                                <label style={{ display: 'flex', alignItems: 'center', gap: '6px', cursor: 'pointer', color: 'var(--color-primary)', fontSize: '13px' }}>
                                    <input type="checkbox" checked={on} onChange={function () { toggle(addon.id); }} style={{ width: '18px', height: '18px', cursor: 'pointer' }} />
                                    {t.enabled}
                                </label>
                            </div>
                        );
                    })}
                </div>
            )}

            {/* Panels for enabled global addons (e.g. Appearance). */}
            {addons.filter(function (a) { return a.scope === 'global' && isAddonEnabled(a.id); }).map(function (addon) {
                var GlobalComponent = addon.Component;
                return (
                    <div key={addon.id} style={{ marginTop: '20px', padding: '15px', backgroundColor: 'var(--color-white)', borderRadius: '10px', border: '2px solid var(--color-light)' }}>
                        <h3 style={{ marginTop: 0, marginBottom: '10px', color: 'var(--color-dark)', fontSize: '15px' }}>{addon.label[lang] || addon.label.en}</h3>
                        <GlobalComponent lang={lang} />
                    </div>
                );
            })}

            <div style={{ marginTop: '24px', padding: '15px', backgroundColor: 'var(--color-lightest)', borderRadius: '10px', border: '1px solid var(--color-light)' }}>
                <h3 style={{ marginTop: 0, marginBottom: '8px', color: 'var(--color-dark)', fontSize: '15px' }}>{t.howToTitle}</h3>
                <p style={{ margin: 0, color: 'var(--color-primary)', fontSize: '13px', lineHeight: 1.6 }}>{t.howToBody}</p>
            </div>
            <p style={{ marginTop: '28px', fontSize: '12px', color: 'var(--color-dark)', opacity: 0.75 }}>
                {t.sourceNotice}{' '}
                <a href="https://github.com/ShogoTakasuka/benchlens" target="_blank" rel="noopener noreferrer">
                    github.com/ShogoTakasuka/benchlens
                </a>
            </p>
        </div>
    );
}

export default AddonsPage;
