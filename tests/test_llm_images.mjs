import assert from 'node:assert/strict';
import { test } from 'node:test';
import { llmWorkError } from '../frontend/src/constants/llmMessages.js';
import { prepareAIImages, prepareImageBlobs } from '../frontend/src/utils/llmImages.js';

const MiB = 1024 * 1024;
const png = [137, 80, 78, 71, 13, 10, 26, 10];
const jpeg = [255, 216, 255];
const gif = 'GIF89a';
const webp = 'RIFF1234WEBP';

function image(header, size, type = '') {
    const bytes = new Uint8Array(size);
    bytes.set(typeof header === 'string' ? new TextEncoder().encode(header) : header);
    return new Blob([bytes], { type });
}

function mockCanvas(sizeFor, width = 4608, height = 3072) {
    const calls = [];
    return {
        calls,
        decode: async (source) => ({
            width,
            height,
            async jpeg(w, h) {
                calls.push({ source, width: w, height: h });
                return image(jpeg, sizeFor(w, h), 'image/jpeg');
            }
        })
    };
}

test('supported photos at the byte limits retain their original blobs regardless of MIME', async () => {
    const photos = [image(png, 8 * MiB, 'application/octet-stream'), image(jpeg, 7 * MiB),
        image(gif, MiB - 48, 'image/gif'), image(webp, 48)];
    const result = await prepareImageBlobs(photos, { decode: () => assert.fail('decoded an unchanged photo') });
    result.forEach((blob, i) => assert.equal(blob, photos[i]));
});

test('BMP and HEIC copies are converted to full-size JPEG when the result fits', async () => {
    const photos = [image('BM', MiB, 'image/bmp'), image('1234ftypheic', MiB, 'image/heic')];
    const { decode, calls } = mockCanvas(() => 1024);
    const result = await prepareImageBlobs(photos, { decode });
    assert.deepEqual(calls, photos.map(source => ({ source, width: 4608, height: 3072 })));
    assert.deepEqual(result.map(blob => blob.type), ['image/jpeg', 'image/jpeg']);
    assert.equal(photos[0].type, 'image/bmp');
    assert.equal(photos[1].type, 'image/heic');
});

test('a single oversized photo shrinks in steps from the original', async () => {
    const large = image(png, 8 * MiB + 1);
    const small = image(gif, MiB);
    const { decode, calls } = mockCanvas(width => width > 1536 ? 8 * MiB + 1 : 3 * MiB);
    const result = await prepareImageBlobs([large, small], { decode });
    assert.deepEqual(calls, [
        { source: large, width: 2048, height: 1365 },
        { source: large, width: 1536, height: 1024 }
    ]);
    assert.equal(result[0].size, 3 * MiB);
    assert.equal(result[1], small);
});

test('four 5 MiB photos fit the combined limit and stay unchanged in separate requests', async () => {
    const photos = Array.from({ length: 4 }, () => image(jpeg, 5 * MiB));
    const { decode, calls } = mockCanvas(() => MiB);
    const result = await prepareImageBlobs(photos, { decode });
    assert.equal(result.reduce((sum, blob) => sum + blob.size, 0), 16 * MiB);
    assert.deepEqual(calls.map(call => call.source), [photos[0]]);
    result.slice(1).forEach((blob, i) => assert.equal(blob, photos[i + 1]));
    const separate = await prepareImageBlobs(photos, { separateRequests: true, decode });
    separate.forEach((blob, i) => assert.equal(blob, photos[i]));
    assert.equal(calls.length, 1);
});

test('an undecodable photo rejects the payload with an actionable message in both languages', async () => {
    await assert.rejects(
        prepareAIImages([image(jpeg, 32), image('1234ftypheic', 32, 'image/heic')], {
            decode: async () => { throw new Error('cannot decode'); }
        }),
        (error) => {
            assert.equal(error.code, 'image_prepare_failed');
            assert.match(llmWorkError(error, 'en'), /browser could not prepare.*PNG, JPEG/);
            assert.match(llmWorkError(error, 'ja'), /ブラウザー.*PNG、JPEG/);
            return true;
        }
    );
});

test('missing images have a dedicated message in both languages', () => {
    assert.equal(llmWorkError({ code: 'images_required' }, 'en'), 'Select at least one image.');
    assert.equal(llmWorkError({ code: 'images_required' }, 'ja'), '画像を1枚以上選んでください。');
});
