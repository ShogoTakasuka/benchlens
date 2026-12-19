/**
 * Addon preferences: which registered addons are enabled (shown in the
 * workspace). Stored as a list of DISABLED ids in localStorage, so newly
 * added addons are enabled by default.
 */

var KEY = 'addon_disabled';

function _getDisabled() {
    try {
        var v = JSON.parse(window.localStorage.getItem(KEY) || '[]');
        return Array.isArray(v) ? v : [];
    } catch (e) {
        return [];
    }
}

export function isAddonEnabled(id) {
    return _getDisabled().indexOf(id) < 0;
}

export function setAddonEnabled(id, enabled) {
    var d = _getDisabled();
    if (enabled) {
        d = d.filter(function (x) { return x !== id; });
    } else if (d.indexOf(id) < 0) {
        d.push(id);
    }
    try { window.localStorage.setItem(KEY, JSON.stringify(d)); } catch (e) { /* ignore */ }
}
