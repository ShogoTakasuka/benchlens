"""All-frame GIF OCR gate. Host: Python stdlib + ffmpeg/ffprobe; OCR: disposable Docker."""
import argparse
from fractions import Fraction
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / 'demo/out'
IMAGE = 'mcr.microsoft.com/playwright/python:v1.65.2-noble'
LIMIT = 2_000_000
MAX_EXPRESSION_TERMS = 16
UPLOADER_MARKERS = ('Add Images to', 'Select Images', 'Take Photo',
                    '画像を追加', '画像を選択', '写真を撮る')
SELECTED_MARKERS = ('Selected:', '選択済み', '選択中', 'Image Size', '画像サイズ',
                    'Upload & Insert', 'アップロードして挿入', 'Clear All', 'すべてクリア')


def pixel_rule_candidate(text):
    """OCR locates an unselected Uploader; button lettering is unnecessary."""
    compact = ''.join(text.split()).casefold()
    has = lambda words: any(''.join(w.split()).casefold() in compact for w in words)
    return has(UPLOADER_MARKERS) and not has(SELECTED_MARKERS)


def green_runs(pixels):
    """Count uninterrupted accent-light runs of at least 12 original pixels."""
    if len(pixels) % 3:
        raise ValueError('Incomplete rgb24 column')
    count = length = 0
    for offset in range(0, len(pixels), 3):
        if all(abs(value - target) <= 14
               for value, target in zip(pixels[offset:offset + 3], (143, 171, 139))):
            length += 1
        else:
            count += length >= 12
            length = 0
    return count + (length >= 12)


def button_blocks(path, width):
    """Read one host-side column, before OCR scaling, at rounded 93% width.

    At width 390 this is x=363: nearby x=362 crosses English button glyphs.
    """
    x = min(width - 1, round(width * .93))
    pixels = run(['ffmpeg', '-v', 'error', '-i', path, '-vf', f'crop=1:ih:{x}:0',
                  '-frames:v', '1', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-'])
    return green_runs(pixels)


def apply_pixel_rule(frame, path, width, cache):
    """A2 runs only after OCR, on candidate frames, and shares decoded results."""
    text = '\n'.join(frame.get(key) or '' for key in ('ocr', 'ocr_3x', 'ocr_4x'))
    if not pixel_rule_candidate(text):
        return
    if path not in cache:
        cache[path] = button_blocks(path, width)
    count = frame['a2_button_blocks'] = cache[path]
    if 0 < count < 3:
        frame['failures'].append('A2')


def content_length(text):
    """Ignore language-toggle labels and decorative symbols in sparse screens."""
    text = re.sub(r'(?<![A-Za-z])(?:EN)+(?![A-Za-z])|日本語', '', text)
    return sum(not c.isspace() and not unicodedata.category(c).startswith('S')
               for c in text)


def rules(text, lang, name, index=0):
    compact = ''.join(text.split()).casefold()
    has = lambda words: any(''.join(w.split()).casefold() in compact for w in words)
    failures = []
    if has(('Show Note Content', 'Show Attachments', 'Place Images', 'Place Images & Text',
            '本文を表示', '添付を表示', '画像・テキストを配置', '画像・テキストを配')) and not has(
            ('Ask AI', 'OCR Note', 'Compare /', '画像についてAI', 'ノートOCR', '比較・分類')) and has(
            ('Select Images', 'Take Photo', 'Add Images to', '画像を選択', '写真を撮る', '画像を追加')):
        failures.append('A')
    if (has(('Loading BenchLens', 'JavaScript may not be working')) or
            (lang == 'en' and 0 <= index < 6 and
             has(('Loading Bench', 'JavaScript may not', 'BenchLens...')))):
        failures.append('B')
    if lang == 'ja' and name != 'lazy-load.gif' and len(compact) < 12 and '読み込み' in compact:
        failures.append('C')
    # Count before case folding (which can expand a single character).
    length = content_length(text)
    sparse_eligible = (Path(name).suffix == '.gif' and
                       Path(name).stem not in ('api-key', 'lazy-load', 'upload-elabftw') and
                       not Path(name).stem.startswith('ai-off'))
    if 0 <= index < 6 and sparse_eligible and length < 15:
        failures.append('D')
    if (0 <= index < 8 and sparse_eligible and length < 40 and
            has(('Loading', '読み込み中'))):
        failures.append('E')
    return failures


def confirmed_rules(first, second, lang, name, third='', index=0):
    initial = rules(first, lang, name, index)
    retry = rules(second, lang, name, index)
    final = rules(third, lang, name, index)
    return [r for r in initial if r == 'B' or
            (r in retry and (r != 'A' or r in final))]


def evaluate_frame(first, second, third, lang, name, index):
    """Use frame-local rules even when OCR pixels are shared across GIFs/indices."""
    initial = set(rules(first, lang, name, index))
    suspect = bool(initial & {'A', 'C', 'D', 'E'})
    retry = set(rules(second, lang, name, index))
    return {'failures': confirmed_rules(first, second, lang, name, third, index),
            'ocr': first, 'ocr_3x': second if suspect else None,
            'ocr_4x': third if 'A' in initial & retry else None,
            'disagrees_3x': suspect and initial != retry}


def consecutive_representatives(hashes):
    """Only consecutive identical pixel frames share OCR; retain every index."""
    result = []
    for i, value in enumerate(hashes):
        result.append(result[-1] if i and value == hashes[i-1] else i)
    return result


def frame_interval(index, fps):
    if fps <= 0 or index < 0:
        raise ValueError('Invalid frame index/fps')
    return index / fps, (index + 1) / fps


def frame_ranges(indices):
    """Inclusive ranges of consecutive frame numbers."""
    indices = sorted(set(indices))
    if any(i < 0 for i in indices):
        raise ValueError('Negative frame index')
    ranges = []
    for i in indices:
        if ranges and i == ranges[-1][1] + 1:
            ranges[-1] = (ranges[-1][0], i)
        else:
            ranges.append((i, i))
    return ranges


def select_expression(indices, *, fps=None):
    ranges = frame_ranges(indices)
    if len(ranges) > MAX_EXPRESSION_TERMS:
        raise ValueError('Use repair_filters for more than 16 frame ranges')
    if fps is None:
        terms = [f'between(n,{a},{b})' for a, b in ranges]
    else:
        terms = [f'gte(t,{a:.9f})*lt(t,{b:.9f})'
                 for a, b in ((frame_interval(a, fps)[0], frame_interval(b, fps)[1])
                              for a, b in ranges)]
    return '1' if not terms else 'not(' + '+'.join(terms) + ')'


def run(args):
    return subprocess.run([str(a) for a in args], check=True, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE).stdout


def probe(path):
    data = json.loads(run(['ffprobe', '-v', 'error', '-select_streams', 'v:0',
                          '-show_streams', '-show_frames', '-show_format', '-of', 'json', path]))
    stream = data['streams'][0]
    frames = data['frames']
    durations = [float(f.get('pkt_duration_time', f.get('duration_time', 0))) for f in frames]
    fps = float(Fraction(stream['r_frame_rate']))
    if not frames or fps <= 0 or any(d <= 0 for d in durations):
        raise ValueError(f'{path}: missing frame timing')
    return stream, durations, fps


def pixel_hashes(path):
    """ffmpeg hashes decoded rgb24 pixels, independent of PNG compression/filtering."""
    output = run(['ffmpeg', '-v', 'error', '-i', path, '-map', '0:v:0',
                  '-pix_fmt', 'rgb24', '-fps_mode', 'passthrough',
                  '-f', 'framehash', '-hash', 'SHA160', '-']).decode()
    return [line.rsplit(',', 1)[1].strip() for line in output.splitlines()
            if line.strip() and not line.startswith('#')]


def ocr_job(work, key, scale):
    """One xargs worker; keys contain only a language and a decoded pixel hash."""
    import fcntl
    target = work / f'{key}-{scale}.png'
    if scale in (3, 4):
        run(['ffmpeg', '-v', 'error', '-threads', '1', '-i', work / f'{key}.png',
             '-vf', f'scale=iw*{scale}:ih*{scale}:flags=lanczos', '-threads', '1',
             '-frames:v', '1', target])
    language = 'jpn+eng' if key.startswith('ja-') else 'eng'
    run(['tesseract', target, target.with_suffix(''), '-l', language, '--psm', '11'])
    # Lock the counter so parallel completions cannot lose progress updates.
    with (work / 'progress.txt').open('r+') as counter:
        fcntl.flock(counter, fcntl.LOCK_EX)
        done, total = map(int, counter.read().split())
        done += 1
        counter.seek(0)
        counter.write(f'{done} {total}')
        counter.truncate()
        print(f'OCR {scale}x: {done}/{total}', file=sys.stderr, flush=True)


def ocr_stages(work):
    """Run inside the single container, using exactly the host's rule functions."""
    records = json.loads((work / 'records.json').read_text())
    keys = sorted({key for record in records for key in record['keys']})

    def stage(jobs, scale):
        (work / 'jobs.txt').write_text(''.join(key + '\n' for key in jobs))
        (work / 'progress.txt').write_text(f'0 {len(jobs)}')
        print(f'OCR {scale}x: 0/{len(jobs)}', file=sys.stderr, flush=True)
        if jobs:
            with (work / 'jobs.txt').open() as source:
                subprocess.run(['xargs', '-r', '-P', '8', '-I', '{}', 'python3', '-B',
                                '/w/ocr-job.py', '{}', str(scale)], stdin=source, check=True)
        return {key: (work / f'{key}-{scale}.txt').read_text() for key in jobs}

    first = stage(keys, 2)
    suspects = sorted({key for record in records for i, key in enumerate(record['keys'])
                       if set(rules(first[key], record['lang'], record['name'], i)) & {'A', 'C', 'D', 'E'}})
    second = stage(suspects, 3)
    persistent_a = sorted({key for record in records for i, key in enumerate(record['keys'])
                           if 'A' in rules(first[key], record['lang'], record['name'], i)
                           and 'A' in rules(second[key], record['lang'], record['name'], i)})
    third = stage(persistent_a, 4)
    (work / 'ocr-results.json').write_text(json.dumps(
        {'first': first, 'second': second, 'third': third}))


def ocr(work, records):
    (work / 'records.json').write_text(json.dumps(records))
    # Copy the rule implementation so both stages and the host use the same functions.
    module_dir = work / 'demo/gate'
    module_dir.mkdir(parents=True)
    shutil.copy2(Path(__file__), module_dir / 'frame_gate.py')
    (work / 'ocr-job.py').write_text(
        "from pathlib import Path\nimport sys\nimport subprocess\n"
        "from frame_gate import ocr_job, error_detail\n"
        "try:\n    ocr_job(Path('/w'), sys.argv[1], int(sys.argv[2]))\n"
        "except (OSError, subprocess.CalledProcessError) as error:\n"
        "    print(error_detail(error), file=sys.stderr)\n    sys.exit(1)\n")
    (work / 'ocr.sh').write_text("""#!/bin/sh
set -eu
export DEBIAN_FRONTEND=noninteractive
export OMP_THREAD_LIMIT=1
export PYTHONPATH=/w/demo/gate
apt-get update >&2
apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-eng tesseract-ocr-jpn ffmpeg >&2
cd /w
python3 -B -c 'from pathlib import Path; from frame_gate import ocr_stages; ocr_stages(Path("/w"))'
""")
    # Inherit stderr to stream apt/OCR progress instead of buffering it until exit.
    subprocess.run(['docker', 'run', '--rm', '-v', f'{work}:/w', '--entrypoint', 'sh',
                    IMAGE, '/w/ocr.sh'], check=True, stdout=sys.stderr, stderr=sys.stderr)
    return json.loads((work / 'ocr-results.json').read_text())


def prepare(path, work, number, known):
    lang = path.parent.name
    stream, durations, fps = probe(path)
    extracted = work / f'gif-{number:04d}'
    extracted.mkdir()
    run(['ffmpeg', '-v', 'error', '-i', path, '-vf', 'format=rgb24',
         '-fps_mode', 'passthrough', '-start_number', '0', extracted / '%06d.png'])
    originals = sorted(extracted.glob('*.png'))
    if len(originals) != len(durations):
        raise ValueError(f'{path}: decoded/probed frame counts differ')
    hashes = pixel_hashes(path)
    if len(hashes) != len(originals):
        raise ValueError(f'{path}: pixel hash frame count differs')
    keys = [f'{lang}-{value}' for value in hashes]
    # Deduplicate across all frames/GIFs, but never across OCR languages.
    fresh = {}
    representatives = []
    first_index = {}
    for i, key in enumerate(keys):
        representatives.append(first_index.setdefault(key, i))
        if key not in known and key not in fresh:
            fresh[key] = i
    if fresh:
        indices = sorted(fresh.values())
        # Decode every frame: a long select expression exceeds ffmpeg's parser depth.
        # Keep only the new representatives below; rmtree removes duplicate PNGs.
        run(['ffmpeg', '-v', 'error', '-i', path, '-vf',
             'format=rgb24,scale=iw*2:ih*2:flags=lanczos',
             '-fps_mode', 'passthrough', '-start_number', '0', extracted / 'scaled-%06d.png'])
        scaled = sorted(extracted.glob('scaled-*.png'))
        if len(scaled) != len(originals):
            raise ValueError(f'{path}: scaled frame count differs')
        for i in indices:
            key = keys[i]
            originals[i].replace(work / f'{key}.png')
            scaled[i].replace(work / f'{key}-2.png')
        known.update(fresh)
    shutil.rmtree(extracted)
    print(f'Prepared {number + 1}: {path.relative_to(ROOT)} '
          f'({len(keys)} frames, {len(fresh)} new, {len(known)} unique total)',
          file=sys.stderr, flush=True)
    return {'gif': str(path.relative_to(ROOT)), 'fps': fps, 'width': stream['width'],
            'durations': durations, 'keys': keys, 'representatives': representatives,
            'lang': lang, 'name': path.name}


def error_detail(error):
    if isinstance(error, subprocess.CalledProcessError) and error.stderr:
        return error.stderr.decode(errors='replace')
    return str(error)


def inspect_all(paths, errors):
    results, records = [], []
    with tempfile.TemporaryDirectory(prefix='frame-gate-', dir=OUT) as temporary:
        work = Path(temporary).resolve()
        known = set()
        for number, path in enumerate(paths):
            try:
                path.relative_to(ROOT)
                if path.suffix != '.gif' or path.parent.name not in ('en', 'ja'):
                    raise ValueError('Expected en/ja GIF inside this workspace')
                records.append(prepare(path, work, number, known))
            except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
                errors.append(f'{path}: {error_detail(error)}')
        if not records:
            return results
        try:
            texts = ocr(work, records)
            pixel_cache = {}
            for record in records:
                frames = []
                for i, key in enumerate(record['keys']):
                    first = texts['first'][key]
                    retry = texts['second'].get(key, '')
                    third = texts.get('third', {}).get(key, '')
                    frame = {'frame': i, 'representative': record['representatives'][i],
                             **evaluate_frame(first, retry, third, record['lang'], record['name'], i)}
                    apply_pixel_rule(frame, work / f'{key}.png', record['width'], pixel_cache)
                    frames.append(frame)
                results.append({k: record[k] for k in ('gif', 'fps', 'width', 'durations')})
                results[-1]['frames'] = frames
                results[-1]['disagreements_3x'] = sum(f['disagrees_3x'] for f in frames)
        except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
            errors.append(f'OCR batch: {error_detail(error)}')
    return results


def compressed_pts(intervals):
    """Subtract removed time, including partial intervals (for the MP4 clock)."""
    if len(intervals) > MAX_EXPRESSION_TERMS:
        raise ValueError('Use repair_filters for more than 16 time intervals')
    if not intervals:
        return 'PTS'
    return 'PTS-(' + '+'.join(f'min(max(T-{a:.9f},0),{b-a:.9f})' for a, b in intervals) + ')/TB'


def repair_filters(bad, durations, *, fps=None):
    """Bound every select/setpts expression, regardless of failed-frame count.

    Work backwards so removing later frames changes neither the indices nor the
    timestamps of the earlier ranges still to be removed. Each filter therefore
    uses original coordinates, even though its input has already been shortened.
    MP4 selection retains the existing GIF-index/fps mapping to its own clock.
    """
    ranges = frame_ranges(bad)
    boundaries = [0.0]
    for duration in durations:
        boundaries.append(boundaries[-1] + duration)
    filters = []
    while ranges:
        batch = ranges[-MAX_EXPRESSION_TERMS:]
        del ranges[-MAX_EXPRESSION_TERMS:]
        indices = [i for a, b in batch for i in range(a, b + 1)]
        intervals = ([(boundaries[a], boundaries[b + 1]) for a, b in batch]
                     if fps is None else
                     [(frame_interval(a, fps)[0], frame_interval(b, fps)[1]) for a, b in batch])
        filters.extend((f"select='{select_expression(indices, fps=fps)}'",
                        f"setpts='{compressed_pts(intervals)}'"))
    return ','.join(filters) if filters else 'null'


def fix(path, result):
    bad = [f['frame'] for f in result['frames'] if f['failures']]
    durations = result['durations']
    if sum(d for i, d in enumerate(durations) if i not in bad) < 5:
        raise ValueError(f'{path}: repair would leave less than 5 seconds')
    # Stage and validate both outputs before replacing either original.
    with tempfile.TemporaryDirectory(prefix='frame-fix-', dir=OUT) as temporary:
        stage = Path(temporary)
        gif = stage / 'fixed.gif'
        vf = repair_filters(bad, durations)
        last = max(i for i in range(len(durations)) if i not in bad)
        run(['ffmpeg', '-v', 'error', '-i', path, '-filter_complex',
             vf + ',split[a][b];[a]palettegen[p];[b][p]paletteuse',
             '-fps_mode', 'passthrough', '-loop', '0', '-final_delay',
             str(round(durations[last]*100)), gif])
        stream, repaired_durations, _ = probe(gif)
        if stream['width'] != 390 or gif.stat().st_size > LIMIT or sum(repaired_durations) < 5:
            raise ValueError(f'{path}: repaired GIF fails width/size/duration limits')
        expected = [d for i, d in enumerate(durations) if i not in bad]
        if len(expected) != len(repaired_durations) or any(abs(a-b) > .011 for a, b in zip(expected, repaired_durations)):
            raise ValueError(f'{path}: repaired GIF did not preserve frame display times')
        mp4 = (path.with_suffix('.mp4') if 'preview' in path.parts
               else OUT / path.parent.name / (path.stem + '.mp4'))
        replacements = [(path, gif)]
        if mp4.exists():
            repaired_mp4 = stage / 'fixed.mp4'
            run(['ffmpeg', '-v', 'error', '-i', mp4, '-vf',
                 repair_filters(bad, durations, fps=result['fps']),
                 '-an', '-c:v', 'libx264', '-crf', '20', '-pix_fmt', 'yuv420p' if stream['height'] % 2 == 0 else 'yuv444p',
                 '-fps_mode', 'vfr', '-movflags', '+faststart', repaired_mp4])
            _, mp4_durations, _ = probe(repaired_mp4)
            if sum(mp4_durations) < 5:
                raise ValueError(f'{mp4}: repair would leave less than 5 seconds')
            replacements.append((mp4, repaired_mp4))
        backup_root = OUT / 'frame-gate-backup'
        backup_root.mkdir(parents=True, exist_ok=True)
        backup = Path(tempfile.mkdtemp(prefix='take-', dir=backup_root))
        for original, _ in replacements:
            saved = backup / original.relative_to(ROOT)
            saved.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(original, saved)
        for original, replacement in replacements:
            shutil.copy2(replacement, original)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--media', type=Path, default=ROOT / 'docs/media')
    parser.add_argument('--only', type=Path, action='append', help='specific GIF; repeatable')
    parser.add_argument('--fix', action='store_true')
    args = parser.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    paths = ([p.resolve() if p.exists() else (args.media / p).resolve() for p in args.only]
             if args.only else sorted(p.resolve() for lang in ('en', 'ja') for p in (args.media / lang).glob('*.gif')))
    report = {'gifs': [], 'errors': []}
    if not paths:
        report['errors'].append('No GIFs selected')
    report['gifs'] = inspect_all(paths, report['errors'])
    if args.fix:
        for attempt in range(3):
            repaired = {}
            for result in report['gifs']:
                if not any(f['failures'] for f in result['frames']):
                    continue
                path = ROOT / result['gif']
                try:
                    # fix() selects every failed frame in a single encode per GIF.
                    fix(path, result)
                    repaired[result['gif']] = result
                except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
                    report['errors'].append(f'{path}: {error_detail(error)}')
            if not repaired:
                break
            # Recheck every repaired GIF together after each removal pass.
            checked_results = inspect_all([ROOT / name for name in repaired], report['errors'])
            for checked in checked_results:
                result = repaired[checked['gif']]
                result.setdefault('before_fix', result['frames'])
                result.setdefault('fix_history', []).append(result['frames'])
                result.update(checked)
                result['fixed'] = True
                result['fix_passes'] = attempt + 1
            if report['errors'] or not any(
                    f['failures'] for result in report['gifs'] for f in result['frames']):
                break
    destination = OUT / 'frame-gate.json'
    destination.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    failed = False
    for result in report['gifs']:
        for frame in result['frames']:
            if frame['failures']:
                failed = True
                print(f"{result['gif']} frame {frame['frame']}: {','.join(frame['failures'])}")
        print(f"{result['gif']}: 3x OCR disagreements: "
              f"{result.get('disagreements_3x', 0)} frames")
    for error in report['errors']:
        print(error, file=sys.stderr)
    print(f'Report: {destination.relative_to(ROOT)}')
    return int(failed or bool(report['errors']))


if __name__ == '__main__':
    sys.exit(main())
