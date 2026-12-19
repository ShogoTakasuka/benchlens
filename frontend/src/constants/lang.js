/**
 * App language hub.
 *
 * Single source of truth for the UI/generation language. The EN/JP toggle calls
 * setLang(); every component that reads the language via useLang() re-renders,
 * and any LLM prompt keyed on getLang() follows automatically.
 *
 * Default is English. A stored preference in localStorage overrides it.
 */

import { useState, useEffect } from 'react';

var STORAGE_KEY = 'app_lang';
var listeners = [];

export function getLang() {
    try {
        var v = window.localStorage.getItem(STORAGE_KEY);
        if (v === 'en' || v === 'ja') return v;
    } catch (e) { /* ignore */ }
    return 'en';
}

export function setLang(lang) {
    if (lang !== 'en' && lang !== 'ja') return;
    try { window.localStorage.setItem(STORAGE_KEY, lang); } catch (e) { /* ignore */ }
    listeners.forEach(function (fn) { fn(lang); });
}

export function subscribeLang(fn) {
    listeners.push(fn);
    return function () {
        listeners = listeners.filter(function (l) { return l !== fn; });
    };
}

/** React hook: current language, re-rendering the component when it changes. */
export function useLang() {
    var s = useState(getLang());
    var lang = s[0];
    var setL = s[1];
    useEffect(function () {
        return subscribeLang(function (l) { setL(l); });
    }, []);
    return lang;
}
