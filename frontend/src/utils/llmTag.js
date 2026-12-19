export function formatLlmTag(res) {
    if (!res || !res.label) return '';
    var model = res.model_source === 'unknown' ? null : res.model;
    return ' · ' + res.label + (model ? ' (' + model + ')' : '');
}

export function nextAiMeta(prevMeta, newText) {
    return newText.trim() ? prevMeta : undefined;
}
