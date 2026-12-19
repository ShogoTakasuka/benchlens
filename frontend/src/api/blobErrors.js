export async function rethrowBlobError(error) {
    const data = error?.response?.data;
    if (data instanceof Blob) {
        const type = data.type.split(';', 1)[0].trim().toLowerCase();
        if (!type || type === 'application/json' || type.endsWith('+json')) {
            try {
                const parsed = JSON.parse(await data.text());
                if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
                    error.response.data = parsed;
                }
            } catch {
                // Preserve the download error even when its response is unreadable.
            }
        }
    }
    throw error;
}
