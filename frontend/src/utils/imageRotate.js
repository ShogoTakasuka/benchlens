/**
 * Lossless 90-degree rotation for the cropper.
 *
 * Rotation is done by drawing the whole image onto a canvas whose size is the
 * rotated bounding box, so every pixel is kept (nothing is cut off). The
 * cropper then works on that rotated image as if it were the original: the
 * crop box is measured against the rotated picture, and the final crop is
 * taken from the full-resolution rotated canvas. Only the final result is
 * encoded (JPEG); the rotation itself does not go through a lossy step.
 */

export function loadImage(src) {
    return new Promise(function (resolve, reject) {
        var img = new Image();
        img.onload = function () { resolve(img); };
        img.onerror = function () { reject(new Error('Could not load image')); };
        img.crossOrigin = 'anonymous';
        img.src = src;
    });
}

/** Bounding box of an image rotated by a multiple of 90 degrees. */
export function rotatedSize(width, height, rotation) {
    var r = ((rotation % 360) + 360) % 360;
    return (r === 90 || r === 270) ? { width: height, height: width } : { width: width, height: height };
}

/**
 * Full-resolution canvas holding `img` rotated clockwise by `rotation`
 * (0 / 90 / 180 / 270). The canvas is exactly the rotated bounding box, so
 * the whole image is inside it.
 */
export function rotatedCanvas(img, rotation) {
    var w = img.naturalWidth || img.width;
    var h = img.naturalHeight || img.height;
    var size = rotatedSize(w, h, rotation);
    var canvas = document.createElement('canvas');
    canvas.width = size.width;
    canvas.height = size.height;
    var ctx = canvas.getContext('2d');
    ctx.translate(size.width / 2, size.height / 2);
    ctx.rotate((((rotation % 360) + 360) % 360) * Math.PI / 180);
    ctx.drawImage(img, -w / 2, -h / 2);
    return canvas;
}

/**
 * A smaller copy of `canvas` for on-screen display (longest side <= maxSide),
 * as an object URL. Display only; crops are always taken from the full-size
 * canvas. Resolves { url, width, height }.
 */
export function displayCopy(canvas, maxSide) {
    var scale = Math.min(1, maxSide / Math.max(canvas.width, canvas.height));
    var src = canvas;
    if (scale < 1) {
        src = document.createElement('canvas');
        src.width = Math.round(canvas.width * scale);
        src.height = Math.round(canvas.height * scale);
        src.getContext('2d').drawImage(canvas, 0, 0, src.width, src.height);
    }
    return new Promise(function (resolve, reject) {
        src.toBlob(function (blob) {
            if (!blob) { reject(new Error('Canvas is empty')); return; }
            resolve({ url: URL.createObjectURL(blob), width: src.width, height: src.height });
        }, 'image/jpeg', 0.92);
    });
}

/**
 * Cut `crop` (pixel crop measured on the displayed image `displayImg`) out of
 * the full-resolution `sourceCanvas`, scaling the coordinates by the
 * display/source ratio. Resolves a JPEG Blob (quality 0.95).
 */
export function cropFromCanvas(sourceCanvas, displayImg, crop) {
    var scaleX = sourceCanvas.width / displayImg.width;
    var scaleY = sourceCanvas.height / displayImg.height;
    var sx = Math.max(0, Math.round(crop.x * scaleX));
    var sy = Math.max(0, Math.round(crop.y * scaleY));
    var sw = Math.min(sourceCanvas.width - sx, Math.round(crop.width * scaleX));
    var sh = Math.min(sourceCanvas.height - sy, Math.round(crop.height * scaleY));
    if (sw <= 0 || sh <= 0) return Promise.reject(new Error('Empty crop'));
    var out = document.createElement('canvas');
    out.width = sw;
    out.height = sh;
    out.getContext('2d').drawImage(sourceCanvas, sx, sy, sw, sh, 0, 0, sw, sh);
    return new Promise(function (resolve, reject) {
        out.toBlob(function (blob) {
            if (!blob) { reject(new Error('Canvas is empty')); return; }
            resolve(blob);
        }, 'image/jpeg', 0.95);
    });
}
