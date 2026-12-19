# A2 calibration frames

These are full, unscaled 390 × 844 frames decoded with host ffmpeg. PNGs use
lossless indexed colour (decoded RGB pixels verified unchanged), totalling
119,947 bytes. No OCR or Docker is needed by the calibration tests.

| PNG | Source GIF at extraction | Zero-based frame | Green blocks |
| --- | --- | ---: | ---: |
| en-crop-7-missing-ai.png | demo/out/frame-gate-backup/take-gwz3dm2k/docs/media/en/crop.gif | 7 | 2 |
| en-crop-9-ai.png | same backup | 9 | 3 |
| ja-select-reorder-5-missing-ai.png | docs/media/ja/select-reorder.gif | 5 | 2 |
| ja-select-reorder-6-ai.png | docs/media/ja/select-reorder.gif | 6 | 3 |

The current `docs/media/en/crop.gif` had already been repaired before these
fixtures were created: its frame 7 contains AI buttons. The local pre-repair
backup preserves the requested original frame numbers. Tests deliberately use
these fixed PNGs so future repairs or recaptures do not change calibration.

Extraction used `ffmpeg -v error -i SOURCE -vf 'select=eq(n\,INDEX)'
-frames:v 1 OUTPUT.png`. Each image retains all original pixels, without cropping
or resizing. The tests check the PNGs, assemble a temporary GIF from them, then
extract and judge each GIF frame with host ffmpeg and the production A2 code.

The sampled column is `round(390 * 0.93) = 363` (nearest pixel to 93% width).
`crop=1:ih:363:0 -frames:v 1 -f rawvideo -pix_fmt rgb24 -` returns one RGB pixel
per row. Each component must be within 14 of (143, 171, 139); each uninterrupted
run must be at least 12 pixels tall. At x=362, English button glyphs split the
bottom green button into two runs, so that adjacent column is unsuitable.

Measured half-open vertical runs at x=363:

| Frame | Runs [start, end) |
| --- | --- |
| en crop 7 | [346, 414), [424, 470) |
| en crop 9 | [346, 414), [424, 492), [502, 570) |
| ja select-reorder 5 | [346, 394), [404, 452) |
| ja select-reorder 6 | [346, 394), [404, 476), [486, 558) |
