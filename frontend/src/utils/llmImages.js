const MIB = 1024 * 1024;
const IMAGE_LIMIT = 8 * MIB;
const BATCH_LIMIT = 16 * MIB;
const MAX_SHRUNK_SIDE = 2048;
const SHRINK_FACTOR = 0.75;
const JPEG_QUALITY = 0.85;

function readBlob(blob, method) {
    return new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(reader.result);
        reader.onerror = () => reject(reader.error);
        reader[method](blob);
    });
}

async function isSupported(blob) {
    // Downloads may arrive as application/octet-stream and camera files may
    // have no MIME type. Match the server's checks on the actual image bytes.
    const prefix = blob.slice(0, 12);
    const bytes = new Uint8Array(await (prefix.arrayBuffer ? prefix.arrayBuffer() : readBlob(prefix, 'readAsArrayBuffer')));
    const header = String.fromCharCode(...bytes);
    return header.startsWith('\x89PNG\r\n\x1a\n') || header.startsWith('\xff\xd8\xff')
        || header.startsWith('GIF87a') || header.startsWith('GIF89a')
        || (header.startsWith('RIFF') && header.slice(8) === 'WEBP');
}

async function decodeImage(blob) {
    const url = URL.createObjectURL(blob);
    try {
        const image = new Image();
        await new Promise((resolve, reject) => {
            image.onload = resolve;
            image.onerror = reject;
            image.src = url;
        });
        return {
            width: image.naturalWidth,
            height: image.naturalHeight,
            jpeg(width, height) {
                const canvas = document.createElement('canvas');
                canvas.width = width;
                canvas.height = height;
                const context = canvas.getContext('2d', { alpha: false });
                context.fillStyle = '#fff';
                context.fillRect(0, 0, width, height);
                context.drawImage(image, 0, 0, width, height);
                if (!canvas.toBlob) {
                    const data = canvas.toDataURL('image/jpeg', JPEG_QUALITY);
                    if (!data.startsWith('data:image/jpeg;base64,')) throw new Error('JPEG encoding failed');
                    const bytes = Uint8Array.from(atob(data.slice(data.indexOf(',') + 1)), char => char.charCodeAt(0));
                    return new Blob([bytes], { type: 'image/jpeg' });
                }
                return new Promise((resolve, reject) => {
                    canvas.toBlob((jpeg) => {
                        if (jpeg?.type === 'image/jpeg') resolve(jpeg);
                        else reject(new Error('JPEG encoding failed'));
                    }, 'image/jpeg', JPEG_QUALITY);
                });
            }
        };
    } finally {
        URL.revokeObjectURL(url);
    }
}

async function redraw(source, previousSide, targetBytes, decode) {
    try {
        const image = await decode(source);
        const originalSide = Math.max(image.width, image.height);
        let side = previousSide ?? originalSide;
        if (targetBytes !== undefined) {
            side = Math.max(1, Math.min(MAX_SHRUNK_SIDE, Math.floor(side * SHRINK_FACTOR)));
        }
        while (true) {
            const scale = side / originalSide;
            const jpeg = await image.jpeg(
                Math.max(1, Math.round(image.width * scale)),
                Math.max(1, Math.round(image.height * scale))
            );
            if (targetBytes === undefined || jpeg.size <= targetBytes) return { blob: jpeg, side };
            if (side === 1) break;
            side = Math.max(1, Math.floor(side * SHRINK_FACTOR));
        }
    } catch {
        throw Object.assign(new Error('Could not prepare the image'), { code: 'image_prepare_failed' });
    }
    throw Object.assign(new Error('The image data is too large'), { code: 'image_too_large' });
}

export async function prepareImageBlobs(blobs, { separateRequests = false, decode = decodeImage } = {}) {
    // Prepare copies for AI only. Keep source blobs for every redraw to avoid
    // repeatedly encoding a previously compressed JPEG.
    const entries = [];
    for (const source of blobs) {
        const output = await isSupported(source) ? { blob: source } : await redraw(
            source, undefined, source.size > IMAGE_LIMIT ? IMAGE_LIMIT : undefined, decode
        );
        entries.push({ source, ...output });
    }
    let total = entries.reduce((sum, entry) => sum + entry.blob.size, 0);
    while (entries.length > 0) {
        const largest = entries.reduce((a, b) => a.blob.size >= b.blob.size ? a : b);
        const excess = separateRequests ? 0 : Math.max(0, total - BATCH_LIMIT);
        if (largest.blob.size <= IMAGE_LIMIT && excess === 0) break;
        const target = Math.min(IMAGE_LIMIT, Math.max(
            Math.floor(BATCH_LIMIT / entries.length), largest.blob.size - excess
        ));
        const output = await redraw(largest.source, largest.side, target, decode);
        total += output.blob.size - largest.blob.size;
        Object.assign(largest, output);
    }
    return entries.map((entry) => entry.blob);
}

export async function blobToBase64(blob) {
    const data = await readBlob(blob, 'readAsDataURL');
    return data.slice(data.indexOf(',') + 1);
}

export async function prepareAIImages(blobs, options) {
    const prepared = await prepareImageBlobs(blobs, options);
    return Promise.all(prepared.map(blobToBase64));
}
