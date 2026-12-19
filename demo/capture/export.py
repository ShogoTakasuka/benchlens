"""Remove declared AI waits, then encode at the existing size/quality ladder."""
import json
from pathlib import Path
import subprocess

from ai_timing import VIDEO_FPS, cut_boundary

LIMIT = 2_000_000


def command(args):
    return subprocess.run(args, check=True, capture_output=True, text=True).stdout


def probe(path):
    data = json.loads(command(["ffprobe", "-v", "error", "-show_entries",
                               "format=duration:stream=codec_type,width,height",
                               "-of", "json", str(path)]))
    return float(data["format"]["duration"]), data["streams"]


def normalize_cuts(cuts):
    """Clamp, discard empty cuts, and merge overlaps or gaps under 20ms."""
    merged = []
    for start, end in sorted((max(0, a), max(0, b)) for a, b in cuts):
        if start >= end:
            continue
        if merged and start - merged[-1][1] < 0.02:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    return merged


def retained_segments(duration, cuts):
    """Validate video-clock cuts and return their ordered complement."""
    cursor = 0.0
    segments = []
    for start, end in sorted(cuts):
        if not (cursor <= start < end <= duration):
            raise ValueError("Invalid or overlapping video cuts")
        if start > cursor:
            segments.append((cursor, start))
        cursor = end
    if cursor < duration:
        segments.append((cursor, duration))
    if not segments:
        raise ValueError("Cuts remove the entire video")
    return segments


def export_video(webm, directory, *, cuts=(), duration_range=(5, 20), min_fps=3, crop_top=0, crop_bottom=0):
    from elab import cropped_height
    height = cropped_height(crop_top, crop_bottom=crop_bottom)
    directory = Path(directory)
    duration, streams = probe(webm)
    if cuts:
        segments = retained_segments(duration, cuts)
        ranges = [(cut_boundary(start), cut_boundary(end)) for start, end in segments]
        ranges = [(start, end) for start, end in ranges if start < end]
        if not ranges:
            raise ValueError("Cuts remove every source frame")
        count = len(ranges)
        filters = [f"[0:v]fps={VIDEO_FPS}:start_time=0" +
                   (f",split={count}" if count > 1 else "") +
                   "".join(f"[src{i}]" for i in range(count))]
        for i, (start, end) in enumerate(ranges):
            filters.append(f"[src{i}]trim=start_frame={start}:end_frame={end},setpts=PTS-STARTPTS[v{i}]")
        filters.append("".join(f"[v{i}]" for i in range(count))
                       + f"concat=n={count}:v=1:a=0[out]")
        cut_video = directory / "cut.mkv"
        command(["ffmpeg", "-y", "-v", "error", "-i", str(webm),
                 "-filter_complex", ";".join(filters), "-map", "[out]", "-an",
                 "-c:v", "libx264", "-crf", "0", str(cut_video)])
        webm = cut_video
        duration, streams = probe(webm)
    low, high = duration_range
    if not low <= duration <= high:
        raise ValueError(f"WARNING: duration {duration:.2f}s is outside {low}–{high}s")
    video = next(s for s in streams if s["codec_type"] == "video")
    if (video["width"], video["height"]) != (390, 844):
        raise ValueError("Expected unscaled 390x844 source video")
    if crop_top or crop_bottom:
        cropped = directory / "cropped.mkv"
        command(["ffmpeg", "-y", "-v", "error", "-i", str(webm), "-vf",
                 f"crop=390:{height}:0:{crop_top}:exact=1", "-an", "-c:v", "libx264",
                 "-pix_fmt", "yuv444p", "-crf", "0", str(cropped)])
        webm = cropped
    _, cropped_streams = probe(webm)
    rendered = next(s for s in cropped_streams if s["codec_type"] == "video")
    if (rendered["width"], rendered["height"]) != (390, height):
        raise ValueError("Unexpected cropped video size")
    mp4 = directory / "capture.mp4"
    command(["ffmpeg", "-y", "-v", "error", "-i", str(webm), "-an", "-c:v", "libx264",
             "-pix_fmt", "yuv420p" if height % 2 == 0 else "yuv444p", "-crf", "20", "-movflags", "+faststart", str(mp4)])
    gif = directory / "capture.gif"
    palette = directory / "palette.png"
    # Preserve CSS-pixel dimensions; trade only colors/dithering and frame rate.
    ladder = [(10, 256, "sierra2_4a"), (10, 128, "none"), (10, 64, "none"),
              (8, 64, "none"), (6, 64, "none"), (5, 64, "none"), (4, 64, "none"),
              (4, 32, "none"), (3, 64, "none"), (3, 32, "none")]
    for fps, colors, dither in ladder:
        if fps < min_fps:
            continue
        width = 390
        filters = f"fps={fps}"
        command(["ffmpeg", "-y", "-v", "error", "-i", str(webm), "-vf",
                 filters + f",palettegen=max_colors={colors}:stats_mode=diff", "-frames:v", "1", str(palette)])
        command(["ffmpeg", "-y", "-v", "error", "-i", str(webm), "-i", str(palette),
                 "-lavfi", filters + f"[v];[v][1:v]paletteuse=dither={dither}:diff_mode=rectangle",
                 "-an", "-loop", "0", str(gif)])
        if gif.stat().st_size <= LIMIT:
            return {"duration_seconds": round(duration, 3), "gif_bytes": gif.stat().st_size,
                    "fps": fps, "gif_width": width, "gif_height": height, "crop_top": crop_top, "crop_bottom": crop_bottom, "gif_colors": colors}, gif, mp4
    raise ValueError("GIF exceeds 2,000,000 bytes at all configured settings")


def report_update(out, entry):
    path = Path(out) / "capture-report.json"
    entries = json.loads(path.read_text()) if path.exists() else []
    entries = [r for r in entries if (r["id"], r["lang"]) != (entry["id"], entry["lang"])]
    entries.append(entry)
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(sorted(entries, key=lambda r: (r["id"], r["lang"])),
                                    ensure_ascii=False, indent=2) + "\n")
    temporary.replace(path)
