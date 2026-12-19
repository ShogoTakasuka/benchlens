/**
 * ThemeAddon (Appearance)
 *
 * A global-scope addon (rendered on the Addons page) that re-skins the app:
 * choose a preset color theme, fine-tune individual colors, and pick English
 * and Japanese fonts. Changes apply live and persist.
 *
 * @module ThemeAddon
 */

import React, { useState } from 'react';
import {
    COLOR_TOKENS, PRESETS, FONT_OPTIONS_EN, FONT_OPTIONS_JA,
    getTheme, applyTheme, defaultTheme, addonButtonStyle
} from '../addons/theme';

var STRINGS = {
    en: {
        presets: 'Preset themes', colors: 'Colors', fontEn: 'English font', fontJa: 'Japanese font',
        reset: 'Reset to default', sample: 'The quick brown fox / 実験ノート 3.14'
    },
    ja: {
        presets: 'プリセットテーマ', colors: 'カラー', fontEn: '英語フォント', fontJa: '日本語フォント',
        reset: '既定に戻す', sample: 'The quick brown fox / 実験ノート 3.14'
    }
};

function ThemeAddon(props) {
    var lang = props.lang === 'ja' ? 'ja' : 'en';
    var t = STRINGS[lang];
    var themeState = useState(getTheme());
    var theme = themeState[0];
    var setThemeState = themeState[1];

    function update(next) {
        setThemeState(next);
        applyTheme(next);
    }
    function applyPreset(key) {
        update(Object.assign({}, theme, { colors: Object.assign({}, PRESETS[key].colors) }));
    }
    function setColor(tokenKey, value) {
        var colors = Object.assign({}, theme.colors);
        colors[tokenKey] = value;
        update(Object.assign({}, theme, { colors: colors }));
    }
    function setFont(which, value) {
        var next = Object.assign({}, theme);
        next[which] = value;
        update(next);
    }
    function reset() {
        update(defaultTheme());
    }

    var selectStyle = { width: '100%', boxSizing: 'border-box', padding: '8px', borderRadius: '6px', border: '1px solid var(--color-light)', fontSize: '14px', marginTop: '4px' };
    var labelStyle = { fontSize: '13px', fontWeight: '600', color: 'var(--color-dark)', marginTop: '12px' };

    return (
        <div>
            {/* Preset themes */}
            <div style={labelStyle}>{t.presets}</div>
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: '6px', marginTop: '6px' }}>
                {Object.keys(PRESETS).map(function (key) {
                    var p = PRESETS[key];
                    return (
                        <button key={key} onClick={function () { applyPreset(key); }}
                            style={{ display: 'flex', alignItems: 'center', gap: '6px', padding: '6px 10px', borderRadius: '6px', border: '1px solid var(--color-light)', backgroundColor: 'var(--color-white)', cursor: 'pointer', fontSize: '12px', color: 'var(--color-dark)' }}>
                            <span style={{ width: '14px', height: '14px', borderRadius: '50%', backgroundColor: p.colors.lightest, border: '2px solid ' + p.colors.primary, boxSizing: 'border-box', display: 'inline-block' }} />
                            {p.name[lang]}
                        </button>
                    );
                })}
            </div>

            {/* Individual colors */}
            <div style={labelStyle}>{t.colors}</div>
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(130px, 1fr))', gap: '8px', marginTop: '6px' }}>
                {COLOR_TOKENS.map(function (tk) {
                    return (
                        <label key={tk.key} style={{ display: 'flex', alignItems: 'center', gap: '6px', fontSize: '12px', color: 'var(--color-dark)' }}>
                            <input type="color" value={theme.colors[tk.key]} onChange={function (e) { setColor(tk.key, e.target.value); }}
                                style={{ width: '28px', height: '28px', border: 'none', background: 'none', cursor: 'pointer', padding: 0 }} />
                            {tk.label[lang]}
                        </label>
                    );
                })}
            </div>

            {/* Fonts */}
            <div style={labelStyle}>{t.fontEn}</div>
            <select value={theme.fontEn} onChange={function (e) { setFont('fontEn', e.target.value); }} style={selectStyle}>
                {FONT_OPTIONS_EN.map(function (f) { return <option key={f.label} value={f.value}>{f.label}</option>; })}
            </select>

            <div style={labelStyle}>{t.fontJa}</div>
            <select value={theme.fontJa} onChange={function (e) { setFont('fontJa', e.target.value); }} style={selectStyle}>
                {FONT_OPTIONS_JA.map(function (f) { return <option key={f.label} value={f.value}>{f.label}</option>; })}
            </select>

            {/* Live sample + reset */}
            <div style={{ marginTop: '12px', padding: '10px', borderRadius: '8px', backgroundColor: 'var(--color-lightest)', border: '1px solid var(--color-light)', color: 'var(--color-dark)', fontSize: '15px' }}>
                {t.sample}
            </div>
            <button onClick={reset} style={addonButtonStyle}>
                {t.reset}
            </button>
        </div>
    );
}

export default ThemeAddon;
