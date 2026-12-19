import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { placementAfterBodyChange } from '../frontend/src/utils/placementReset.js';

const target = { kind: 'gap', path: [1] };

test('a picked position is dropped when the body text is renewed', () => {
    const picked = { mode: 'pick', target };
    assert.deepEqual(placementAfterBodyChange(picked, '<p>a</p>', '<p>b</p>'), { mode: 'pick', target: null });
});

test('a picked position stays while the body text is the same', () => {
    const picked = { mode: 'pick', target };
    assert.equal(placementAfterBodyChange(picked, '<p>a</p>', '<p>a</p>'), picked);
});

test('below-the-image and end-of-note are not changed by a new body', () => {
    const image = { mode: 'image', target: null };
    const end = { mode: 'end', target: null };
    assert.equal(placementAfterBodyChange(image, 'a', 'b'), image);
    assert.equal(placementAfterBodyChange(end, 'a', 'b'), end);
    const noTarget = { mode: 'pick', target: null };
    assert.equal(placementAfterBodyChange(noTarget, 'a', 'b'), noTarget);
});

test('PlacementSelect applies the reset on a body change only, not on first render', () => {
    const src = readFileSync(new URL('../frontend/src/components/LLMOptions.jsx', import.meta.url), 'utf8');
    assert.match(src, /var lastBody = useRef\(props\.rawBody\)/);
    assert.match(src, /if \(lastBody\.current === props\.rawBody\) return;/);
    assert.match(src, /placementAfterBodyChange\(value, prevBody, props\.rawBody\)/);
    assert.match(src, /\[props\.rawBody\]/);
});
