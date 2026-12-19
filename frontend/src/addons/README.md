# Addons

An **addon** is a self-contained feature panel shown in the Uploader workspace.
The app renders a toggle button and a panel for every registered addon, so
adding a feature does not touch the Uploader — you write one component and
register it. The built-in **Ask AI**, **OCR**, **Compare / Classify / Critique**
and **Appearance** panels are themselves addons (see `builtin.js`), so the
app dogfoods this same API.

## Add an addon in 2 steps

### 1. Write a component

Create `src/components/MyAddon.jsx`. It receives these context props:

| prop | description |
|------|-------------|
| `api` | eLabFTW API client (`elabApi`); requests are authenticated on the server via the login session |
| `experiment` | current experiment `{ id, title, ... }` |
| `existingImages` | image uploads already attached `[{ id, real_name, long_name }]` |
| `newFiles` | `File` objects the user just selected (not yet uploaded) |
| `newPreviews` | object URLs matching `newFiles` (thumbnails) |
| `rawBody` | experiment body HTML (with `app/download.php` image src) |
| `displayBody` | the same body with image src rewritten to lazy-loading placeholders (`utils/lazyImages.js`; images are fetched when visible), for previews such as `PlacementSelect` |
| `guardedPatch(newBody)` | compares the current note with `rawBody` before saving; rejects on conflict or failure |
| `lang` | current UI language (`'en'` \| `'ja'`) |
| `onSaved` | call after writing to the note, to reload the view |

Useful `api` helpers: `getLLMStatus()`, `askLLM(question, images, model)`,
`extractFromImage(images, model)`, `getUploadBase64(expId, uploadId)`,
and `getUploadBlob(expId, uploadId)`. Build body HTML with `DOMParser` and
escape model/user text.

Vision-based addons should call `api.getLLMStatus()` and render nothing when it
is not enabled ("operate as if none"), like the built-ins.

```jsx
import React, { useState } from 'react';

var STRINGS = {
  en: { title: 'Word count', run: 'Count', result: function (n) { return 'Body length: ' + n; } },
  ja: { title: '文字数', run: '数える', result: function (n) { return '本文の長さ: ' + n; } }
};

function WordCount(props) {
  var t = STRINGS[props.lang] || STRINGS.en;
  var s = useState(null); var count = s[0]; var setCount = s[1];
  return (
    <div>
      <button onClick={function () { setCount((props.rawBody || '').replace(/<[^>]+>/g, '').length); }}>
        {t.run}
      </button>
      {count !== null && <div style={{ marginTop: 8 }}>{t.result(count)}</div>}
    </div>
  );
}

export default WordCount;
```

### 2. Register it

Add to `src/addons/builtin.js` (or your own module imported once at startup):

```js
import { registerAddon } from './registry';
import WordCount from '../components/WordCount';
registerAddon({
  id: 'word-count',
  label: { en: 'Word count', ja: '文字数' },
  Component: WordCount
});
```

That's it — a toggle button and panel appear automatically, in both languages.

If your addon needs the vision LLM, add `requiresLLM: true`:

```js
registerAddon({
  id: 'my-vision-addon',
  requiresLLM: true,
  label: { en: 'My vision addon', ja: 'ビジョンアドオン' },
  Component: MyVisionAddon
});
```

Such addons are hidden entirely (toggle button and Add-ons page entry) when
AI is off (no enabled LLMs in the configuration) or the user has no
available LLMs. The three built-in AI panels (`ai-qa`, `ocr`, `compare`) are registered this way.

Addons default to the experiment workspace. Pass `scope: 'global'` for an
app-wide settings panel that is rendered on the Add-ons page instead (the
built-in Appearance addon does this).

## Writing into the note

Save with `await guardedPatch(newBody)` using HTML rebuilt from the current `rawBody`.
On rejection, show the error and keep the draft for retry. Call `onSaved` after success.

Addons that append a generated block to the experiment body should reuse the
shared helpers so behaviour stays consistent with the built-in AI panels:

- `components/LLMOptions.jsx`
  - `PlacementSelect` — lets the user choose where the block goes: below the
    source image (default), at the end of the note, or a position tapped in a
    read-only preview of the note (gaps between blocks, table cells, gaps
    inside accordions at any depth). `resolvePlacement(placement, longName)`
    turns the choice into a target (`{ kind: 'path', path, slot }`, see
    `utils/noteDom.js`).
  - `OutputLangSelect` — answer language (`ja` / `en`, optionally `auto`);
    `outputLangInstruction(lang)` is the sentence to append to a prompt.
- `utils/noteDom.js`
  - `insertAtTarget(doc, target, nodeOrNodes)` inserts at a resolved target and
    keeps the order of several nodes; returns `false` when the target cannot be
    resolved (fall back to `{ kind: 'end' }`).
  - `parseBody`, `findImageByLongName`, `insertAfterImageGroup` for the DOM work.

Build note HTML with `document.createElement` + `textContent` (never string
concatenation of model output) and use fixed inline colours, not `var(--color-*)`,
because the body is also rendered inside eLabFTW.

## Notes

- This is a **compile-time** registry (addons are part of the build). It is
  intentionally not a runtime plugin loader (no sandboxing/versioning needed).
- Need a **server endpoint**? Add a FastAPI router in the backend and
  `app.include_router(...)` in `main.py` (the LLM endpoints follow this shape).
  Reuse the existing `/api/llm/*` provider layer where possible.
- `id` must be unique; duplicate ids are ignored.
