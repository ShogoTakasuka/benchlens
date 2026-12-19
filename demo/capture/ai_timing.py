"""Shared source-frame boundaries for recording cuts, validation and export."""
from math import ceil, floor

VIDEO_FPS = 25
# A mutation timestamp and a recorded frame can straddle a paint/encoder tick.
PAINT_PADDING_FRAMES = 2


def cut_boundary(seconds):
    """First frame starting at or after an edit boundary."""
    return ceil(round(seconds * VIDEO_FPS, 8))


def missing_frame_range(interval_ms, page_created_epoch, page_created_latest_epoch=None):
    """Return the half-open range of frames that may contain the loading UI."""
    start_ms, end_ms = interval_ms
    earliest = page_created_epoch * 1000
    latest = (page_created_latest_epoch or page_created_epoch) * 1000
    start = floor((start_ms - latest) * VIDEO_FPS / 1000) - PAINT_PADDING_FRAMES
    end = floor((end_ms - earliest) * VIDEO_FPS / 1000) + 1 + PAINT_PADDING_FRAMES
    return max(0, start), max(0, end)


def ai_missing_frames_removed(intervals_ms, page_created_epoch, cuts, page_created_latest_epoch=None):
    """Check that every possible loading frame is inside a cut."""
    merged = []
    for start, end in sorted((cut_boundary(a), cut_boundary(b)) for a, b in cuts):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    for interval in intervals_ms:
        start, end = missing_frame_range(interval, page_created_epoch, page_created_latest_epoch)
        if start < end and not any(a <= start and end <= b for a, b in merged):
            return False
    return True
