export function pendingLoginEntry(id, pending, deadline) {
    const { handle, kind, phase } = pending;
    const entry = { id, handle, kind, phase, deadline };
    if (phase !== 'started') return entry;

    try {
        const url = new URL(pending.url);
        if (url.protocol === 'https:') {
            entry.url = url.href;
            if (kind === 'chatgpt') entry.deviceCode = pending.code;
        }
    } catch {
        // Keep cancel available if the sign-in URL is missing or malformed.
    }
    return entry;
}
