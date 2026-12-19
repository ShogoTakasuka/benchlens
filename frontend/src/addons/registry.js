/**
 * Addon registry.
 *
 * An "addon" is a self-contained feature panel shown in the Uploader workspace
 * (like the built-in Ask AI, OCR and Compare panels). The Uploader renders a toggle
 * button and a panel for every registered addon, so adding a feature is just:
 *
 *   1. Write a React component that accepts the addon context props (below).
 *   2. registerAddon({ id, label: { en, ja }, Component }).
 *
 * Addon context props passed to every addon Component:
 *   - api           eLabFTW API client (elabApi); authenticated server-side via the session
 *   - experiment    the current experiment ({ id, title, ... })
 *   - existingImages image uploads already attached to the note [{id, real_name, long_name}]
 *   - newFiles      File objects the user just selected (not yet uploaded)
 *   - newPreviews   object URLs matching newFiles (for thumbnails)
 *   - rawBody       the experiment body HTML (with app/download.php image src)
 *   - displayBody   the same body with image src rewritten to lazy-loading
 *                   placeholders (utils/lazyImages.js), for previews
 *   - lang          current UI language ('en' | 'ja')
 *   - onSaved       call after writing to the note, to reload the view
 *
 * Addons that use the vision model should call api.getLLMStatus() and hide
 * themselves when it is not enabled ("operate as if none"), as the built-ins do.
 *
 * This is a compile-time registry (addons are part of the build); it is
 * deliberately not a runtime plugin loader. Addons needing a server endpoint
 * should add a FastAPI router in the backend and include it in main.py.
 */

var _addons = [];

/**
 * @param {Object} addon
 * @param {string} addon.id - unique id
 * @param {{en: string, ja: string}} addon.label - toggle button / panel title
 * @param {Function} addon.Component - React component receiving the context props
 * @param {'workspace'|'global'} [addon.scope] - 'workspace' (default) renders in the
 *        Uploader; 'global' renders on the Add-ons page as an app-wide settings panel
 *        and receives only { lang } as props.
 * @param {boolean} [addon.requiresLLM] - true if the addon needs the vision LLM.
 *        Such addons are hidden when AI is off (no enabled LLMs in the
 *        configuration) or the user has no available LLMs.
 */
export function registerAddon(addon) {
    if (!addon || !addon.id || !addon.Component) return;
    if (_addons.some(function (a) { return a.id === addon.id; })) return;
    _addons.push(addon);
}

export function getAddons() {
    return _addons.slice();
}
