/**
 * Theme (appearance) model for the Appearance addon.
 *
 * Colors and fonts are applied as CSS variables on the document root and
 * persisted in localStorage, so the whole app re-skins live and the choice
 * survives reloads. Components read these variables via var(--color-*) /
 * the body font stack.
 */

var STORAGE_KEY = 'app_theme';

export var addonButtonStyle = {
    marginTop: '10px', padding: '8px 14px', borderRadius: '6px',
    border: '1px solid var(--color-light)', backgroundColor: 'var(--color-white)',
    color: 'var(--color-primary)', cursor: 'pointer', fontSize: '13px'
};

// Semantic color tokens -> CSS variable. Kept in sync with index.css :root.
export var COLOR_TOKENS = [
    { key: 'primary', cssVar: '--color-primary', label: { en: 'Primary', ja: '主要色' } },
    { key: 'light', cssVar: '--color-light', label: { en: 'Accent', ja: 'アクセント' } },
    { key: 'lightest', cssVar: '--color-lightest', label: { en: 'Background', ja: '背景' } },
    { key: 'surface', cssVar: '--color-white', label: { en: 'Surface / cards', ja: '面/カード' } },
    { key: 'dark', cssVar: '--color-dark', label: { en: 'Text', ja: '文字' } },
    { key: 'danger', cssVar: '--color-danger', label: { en: 'Danger', ja: '警告/削除' } },
    { key: 'chip', cssVar: '--color-chip', label: { en: 'Selection', ja: '選択' } },
    { key: 'panel2', cssVar: '--color-panel2', label: { en: 'Panel', ja: 'パネル' } }
];

export var PRESETS = {
    green: { name: { en: 'Green', ja: 'グリーン' }, colors: { primary: '#5A7863', light: '#90AB8B', lightest: '#EBF4DD', surface: '#ffffff', dark: '#3B4953', danger: '#dc3545', chip: '#DCEACE', panel2: '#F4F9EE' } },
    ocean: { name: { en: 'Ocean', ja: 'オーシャン' }, colors: { primary: '#2f6f8f', light: '#7fb0c4', lightest: '#e3f0f5', surface: '#ffffff', dark: '#22384a', danger: '#dc3545', chip: '#cfe6ef', panel2: '#eef6fa' } },
    sunset: { name: { en: 'Sunset', ja: 'サンセット' }, colors: { primary: '#b5651d', light: '#d9a066', lightest: '#f6ecdf', surface: '#ffffff', dark: '#5a3b24', danger: '#c0392b', chip: '#f0dcc2', panel2: '#faf3e9' } },
    berry: { name: { en: 'Berry', ja: 'ベリー' }, colors: { primary: '#6d4b7a', light: '#a488b0', lightest: '#efe7f2', surface: '#ffffff', dark: '#3e2a4a', danger: '#c0392b', chip: '#e2d4e8', panel2: '#f6f1f8' } },
    slate: { name: { en: 'Slate', ja: 'スレート' }, colors: { primary: '#4a5568', light: '#94a3b8', lightest: '#eef1f4', surface: '#ffffff', dark: '#2d3748', danger: '#dc3545', chip: '#dbe2ea', panel2: '#f4f6f8' } },
    dark: { name: { en: 'Dark', ja: 'ダーク' }, colors: { primary: '#6f9a7d', light: '#7d9285', lightest: '#1c211e', surface: '#262d28', dark: '#e6ebe6', danger: '#e0576a', chip: '#33413a', panel2: '#232a26' } }
};

export var FONT_OPTIONS_EN = [
    { label: 'System', value: "'Segoe UI', Inter, system-ui, Avenir, Helvetica, Arial, sans-serif" },
    { label: 'Georgia (serif)', value: "Georgia, 'Times New Roman', serif" },
    { label: 'Times New Roman', value: "'Times New Roman', Times, serif" },
    { label: 'Helvetica', value: 'Helvetica, Arial, sans-serif' },
    { label: 'Verdana', value: 'Verdana, Geneva, sans-serif' },
    { label: 'Courier New', value: "'Courier New', Courier, monospace" }
];

export var FONT_OPTIONS_JA = [
    { label: 'システム', value: "'Hiragino Sans', 'Yu Gothic', 'Noto Sans JP', Meiryo, sans-serif" },
    { label: '游ゴシック', value: "'Yu Gothic', YuGothic, sans-serif" },
    { label: 'ヒラギノ角ゴ', value: "'Hiragino Sans', 'Hiragino Kaku Gothic ProN', sans-serif" },
    { label: 'メイリオ', value: 'Meiryo, sans-serif' },
    { label: '游明朝（明朝体）', value: "'Yu Mincho', YuMincho, 'MS Mincho', serif" },
    { label: 'Noto Sans JP', value: "'Noto Sans JP', sans-serif" }
];

export function defaultTheme() {
    return {
        colors: Object.assign({}, PRESETS.green.colors),
        fontEn: FONT_OPTIONS_EN[0].value,
        fontJa: FONT_OPTIONS_JA[0].value
    };
}

export function getTheme() {
    var d = defaultTheme();
    try {
        var v = JSON.parse(window.localStorage.getItem(STORAGE_KEY) || 'null');
        if (v) {
            return {
                colors: Object.assign({}, d.colors, v.colors || {}),
                fontEn: v.fontEn || d.fontEn,
                fontJa: v.fontJa || d.fontJa
            };
        }
    } catch (e) { /* ignore */ }
    return d;
}

/** Relative luminance (0..1) of a #rrggbb color. */
function _luminance(hex) {
    var m = /^#?([0-9a-f]{6})$/i.exec(hex || '');
    if (!m) return 1;
    var n = parseInt(m[1], 16);
    var r = (n >> 16) & 255, g = (n >> 8) & 255, b = n & 255;
    return (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255;
}

export function applyTheme(theme) {
    var root = document.documentElement;
    COLOR_TOKENS.forEach(function (tk) {
        var c = theme.colors && theme.colors[tk.key];
        if (c) root.style.setProperty(tk.cssVar, c);
    });
    if (theme.fontEn) root.style.setProperty('--font-en', theme.fontEn);
    if (theme.fontJa) root.style.setProperty('--font-ja', theme.fontJa);
    // Adapt native controls (scrollbars, selects, color inputs) to a dark
    // surface automatically, so any dark-ish theme looks right.
    var surface = theme.colors && theme.colors.surface;
    root.style.colorScheme = _luminance(surface) < 0.4 ? 'dark' : 'light';
    try { window.localStorage.setItem(STORAGE_KEY, JSON.stringify(theme)); } catch (e) { /* ignore */ }
}

export function applyStoredTheme() {
    applyTheme(getTheme());
}
