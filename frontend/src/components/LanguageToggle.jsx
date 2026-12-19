/**
 * LanguageToggle
 *
 * Fixed EN / 日本語 switch, always visible. Sets the app language via the
 * language hub; all components using useLang() update immediately.
 *
 * @module LanguageToggle
 */

import React from 'react';
import { useLang, setLang } from '../constants/lang';

function LanguageToggle(props) {
    var lang = useLang();
    function btnStyle(active) {
        return {
            padding: '3px 8px',
            border: 'none',
            borderRadius: '5px',
            fontSize: '12px',
            fontWeight: '700',
            cursor: 'pointer',
            backgroundColor: active ? 'var(--color-primary)' : 'transparent',
            color: active ? '#fff' : 'var(--color-primary)'
        };
    }
    var wrapStyle = {
        display: 'flex',
        gap: '2px',
        padding: '2px',
        backgroundColor: 'var(--color-lightest)',
        border: '1px solid var(--color-light)',
        borderRadius: '7px',
        boxShadow: '0 1px 3px rgba(0,0,0,0.2)'
    };
    // `inline` lets a parent place this inside its own fixed cluster.
    if (!props || !props.inline) {
        wrapStyle = Object.assign({ position: 'fixed', top: '6px', right: '6px', zIndex: 2000 }, wrapStyle);
    }
    return (
        <div style={wrapStyle}>
            <button onClick={function () { setLang('en'); }} style={btnStyle(lang === 'en')}>EN</button>
            <button onClick={function () { setLang('ja'); }} style={btnStyle(lang === 'ja')}>日本語</button>
        </div>
    );
}

export default LanguageToggle;
