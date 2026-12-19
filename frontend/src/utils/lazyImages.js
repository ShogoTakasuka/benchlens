/**
 * Lazy loading of authenticated note images.
 *
 * eLabFTW uploads need an authenticated request (the app proxies them), so a
 * note body cannot simply point <img src> at the server. Instead the body is
 * rewritten so every note image becomes
 *
 *   <img src="<transparent gif>" data-lazy-upload="<upload id>" data-lazy-name="<long_name>">
 *
 * and ONE IntersectionObserver per page fetches the bytes when an image
 * actually scrolls into view. Images inside a closed accordion are not
 * visible, so they are not fetched until the accordion is opened. Nothing is
 * downloaded up front, so the note text and every panel are usable at once.
 *
 * Fetched blob URLs are cached per (experiment, upload) for the session, so
 * re-rendering the same image (note view, placer preview, thumbnails) never
 * fetches twice.
 */

export var TRANSPARENT_GIF = 'data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7';

var cache = {};   // "<api base>|expId:uploadId" -> Promise<blobUrl>

/**
 * Forget every cached image and release its blob URL. Called on logout and
 * whenever a new connection is made, so a later login in the same tab (a
 * shared lab tablet) can never be shown a previous user's images.
 */
export function clearUploadCache() {
    var old = cache;
    cache = {};
    Object.keys(old).forEach(function (key) {
        old[key].then(function (url) {
            try { URL.revokeObjectURL(url); } catch (e) { /* already gone */ }
        }).catch(function () { /* a failed load has nothing to release */ });
    });
}

/** Escape a value for use inside a double-quoted HTML attribute. */
function attr(value) {
    return String(value == null ? '' : value)
        .replace(/&/g, '&amp;')
        .replace(/"/g, '&quot;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;');
}

export function loadUploadBlob(api, experimentId, uploadId) {
    // The key includes the connection (proxy base URL): the same experiment
    // and upload ids on another server are different files.
    var key = (api && api.finalBaseURL ? api.finalBaseURL : '') + '|' + experimentId + ':' + uploadId;
    if (!cache[key]) {
        cache[key] = api.getUploadBlob(experimentId, uploadId).catch(function (err) {
            delete cache[key];   // allow a retry later
            throw err;
        });
    }
    return cache[key];
}

/**
 * Rewrite a note body so its images load lazily. `uploads` is the upload list
 * of the experiment (needs long_name and id). Images whose upload is unknown
 * are left untouched.
 */
export function rewriteBodyForLazyImages(bodyHtml, uploads) {
    if (!bodyHtml) return bodyHtml;
    var byName = {};
    (uploads || []).forEach(function (u) { if (u && u.long_name) byName[u.long_name] = u; });
    return bodyHtml.replace(/src="app\/download\.php\?f=([^"]+)"/gi, function (full, longName) {
        var u = byName[longName];
        if (!u) return full;
        // u.id comes from the eLabFTW server's JSON: escape it so a crafted
        // value cannot close the attribute and add others.
        return 'src="' + TRANSPARENT_GIF + '" data-lazy-upload="' + attr(u.id) + '" data-lazy-name="' + longName + '"';
    });
}

/**
 * Watch `root` (and everything later added under it) for lazy images and load
 * each one the first time it becomes visible. Returns a dispose function.
 */
export function installLazyImages(root, api, experimentId) {
    if (!root || typeof IntersectionObserver === 'undefined') return function () {};

    function load(img) {
        var uploadId = img.getAttribute('data-lazy-upload');
        if (!uploadId) return;
        img.removeAttribute('data-lazy-upload');
        img.setAttribute('data-lazy-loading', '');
        loadUploadBlob(api, experimentId, uploadId).then(function (url) {
            img.src = url;
            img.removeAttribute('data-lazy-loading');
        }).catch(function () {
            img.removeAttribute('data-lazy-loading');
            img.setAttribute('data-lazy-error', '');
        });
    }

    var io = new IntersectionObserver(function (entries) {
        entries.forEach(function (e) {
            if (e.isIntersecting) { io.unobserve(e.target); load(e.target); }
        });
    }, { rootMargin: '200px 0px' });

    function scan() {
        var imgs = root.querySelectorAll('img[data-lazy-upload]');
        for (var i = 0; i < imgs.length; i++) {
            if (!imgs[i].__lazyObserved) { imgs[i].__lazyObserved = true; io.observe(imgs[i]); }
        }
    }
    scan();
    var mo = new MutationObserver(scan);
    mo.observe(root, { childList: true, subtree: true });
    return function () { mo.disconnect(); io.disconnect(); };
}
