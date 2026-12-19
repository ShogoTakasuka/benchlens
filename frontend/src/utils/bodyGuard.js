// Returns the latest body on conflict; a failed read or write rejects.
export async function patchBodyIfUnchanged(rawBody, readBody, patchBody) {
    var latestBody = await readBody();
    if (latestBody !== rawBody) return { body: latestBody };
    await patchBody();
    return null;
}
