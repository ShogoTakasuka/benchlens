"""Host preflight/archive and container-only canvas sanitization (stdlib + Playwright)."""
import argparse
import base64
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

NAMES = ('P1', 'P1J', 'P3', 'P4', 'P5', 'P6', 'P7')


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def check_layout(photos):
    allowed = {f'{n}.jpg' for n in NAMES} | {'.clean.json', 'notes.json', 'README.md'}
    unexpected = sorted(p.name for p in photos.iterdir()
                        if p.name not in allowed or not p.is_file() or p.is_symlink()) if photos.exists() else []
    if unexpected:
        raise ValueError('Unexpected files: ' + ', '.join(unexpected)
                         + '\n元の写真は demo/photos-inbox/ に置いてください')


def validated_clean(photos, names=NAMES):
    check_layout(photos)
    record = photos / '.clean.json'
    clean = json.loads(record.read_text()) if record.exists() else {}
    if not isinstance(clean, dict):
        raise ValueError('Invalid .clean.json')
    for name in names:
        path = photos / f'{name}.jpg'
        if path.exists():
            verify_jpeg(path.read_bytes())
            if clean.get(path.name) != digest(path):
                raise ValueError(f'{path.name}: SHA-256 mismatch; reimport from inbox')
    return {f'{n}.jpg': clean[f'{n}.jpg'] for n in names if (photos / f'{n}.jpg').is_file()}


def placeholder_hashes(root):
    hashes = json.loads((root / 'sha256.json').read_text())
    if not isinstance(hashes, dict):
        raise ValueError('Invalid placeholder sha256.json')
    for name in NAMES:
        for kind in ('original', 'imported'):
            if not isinstance(hashes[name][kind], str) or not re.fullmatch('[0-9a-f]{64}', hashes[name][kind]):
                raise ValueError(f'{name}: placeholder hashes not generated; run demo/make-placeholders.sh')
        if digest(root / f'{name}.jpg') != hashes[name]['original']:
            raise ValueError('Stale placeholder hashes; run demo/make-placeholders.sh')
    return hashes


def reject_placeholder(value, hashes):
    if any(value in (item['original'], item['imported']) for item in hashes.values()):
        raise ValueError('仮の写真(見本)が入っています')


def originals(inbox, photos, placeholders):
    check_layout(photos)
    hashes = placeholder_hashes(placeholders)
    found = {name: [] for name in NAMES}
    for path in inbox.iterdir() if inbox.exists() else []:
        match = re.fullmatch(r'(P1J?|P[3-7])\.(heic|jpe?g)', path.name, re.I)
        if not match and re.search(r'\.(heic|jpe?g)$', path.name, re.I):
            raise ValueError(f'Unsupported photo number: {path.name}; expected P1, P1J, P3–P7')
        if match:
            if not path.is_file() or path.is_symlink():
                raise ValueError(f'Expected a regular photo: {path.name}')
            found[match[1].upper()].append(path)
    duplicates = [name for name, paths in found.items() if len(paths) > 1]
    # A replacement may repair an invalid imported file; all retained files must verify.
    clean = json.loads((photos / '.clean.json').read_text()) if (photos / '.clean.json').exists() else {}
    if not isinstance(clean, dict):
        raise ValueError('Invalid .clean.json')
    missing = []
    for name, paths in found.items():
        if paths:
            for path in paths:
                reject_placeholder(digest(path), hashes)  # Original HEIC bytes, before sips.
        else:
            path = photos / f'{name}.jpg'
            if not path.is_file():
                missing.append(name)
            else:
                verify_jpeg(path.read_bytes())
                if clean.get(path.name) != digest(path):
                    raise ValueError(f'{path.name}: SHA-256 mismatch; reimport from inbox')
                reject_placeholder(digest(path), hashes)
    if missing or duplicates:
        raise ValueError(f'Missing: {", ".join(missing) or "none"}; duplicate numbers: {", ".join(duplicates) or "none"}. Nothing changed.')
    if any(p.suffix.lower() == '.heic' for paths in found.values() for p in paths) and not shutil.which('sips'):
        raise ValueError('HEIC requires macOS sips. Nothing changed.')
    return {name: paths[0] for name, paths in found.items() if paths}


def prepare(inbox, photos, archive, staging, placeholders):
    selected = originals(inbox, photos, placeholders)
    archive.mkdir(parents=True, exist_ok=True)
    hashes = placeholder_hashes(placeholders)
    # Complete conversions and input rejection before moving any original.
    with tempfile.TemporaryDirectory(dir=archive) as temporary:
        temporary = Path(temporary)
        for name, source in selected.items():
            target = temporary / f'{name}.jpg'
            if source.suffix.lower() == '.heic':
                subprocess.run(['sips', '-s', 'format', 'jpeg', str(source), '--out', str(target)], check=True)
            else:
                shutil.copyfile(source, target)
            reject_placeholder(digest(target), hashes)
        staging.mkdir(parents=True, exist_ok=True)
        for name, source in selected.items():
            stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
            destination = archive / f'{stamp}-{source.name}'
            with destination.open('xb') as saved, source.open('rb') as incoming:
                shutil.copyfileobj(incoming, saved)
            source.unlink()
            shutil.copyfile(temporary / f'{name}.jpg', staging / f'{name}.jpg')


def verify_jpeg(data):
    """Parse JPEG header segments and reject APP1 (Exif/XMP, including GPS IFDs)."""
    if not data.startswith(b'\xff\xd8') or not data.endswith(b'\xff\xd9'):
        raise ValueError('Not a complete JPEG')
    offset = 2
    while offset < len(data):
        if data[offset] != 255:
            raise ValueError('Invalid JPEG marker')
        while data[offset] == 255:
            offset += 1
        marker = data[offset]
        offset += 1
        if marker in (0xDA, 0xD9):  # scan data / end
            return
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            continue
        length = int.from_bytes(data[offset:offset+2], 'big')
        if length < 2 or offset + length > len(data):
            raise ValueError('Invalid JPEG segment length')
        payload = data[offset+2:offset+length]
        if marker == 0xE1 or b'Exif\x00\x00' in payload or b'GPS' in payload:
            raise ValueError('JPEG contains APP1 / Exif / GPS metadata')
        offset += length
    raise ValueError('Missing JPEG scan')


def sanitized_bytes(page, source):
    encoded = base64.b64encode(source.read_bytes()).decode('ascii')
    result = page.evaluate('''async encoded => {
                    const image = new Image();
                    image.src = 'data:image/jpeg;base64,' + encoded;
                    await image.decode(); // Chromium applies EXIF orientation by default.
                    const scale = Math.min(1, 2048 / Math.max(image.naturalWidth, image.naturalHeight));
                    const canvas = document.createElement('canvas');
                    canvas.width = Math.max(1, Math.round(image.naturalWidth * scale));
                    canvas.height = Math.max(1, Math.round(image.naturalHeight * scale));
                    const context = canvas.getContext('2d');
                    context.fillStyle = '#fff'; context.fillRect(0, 0, canvas.width, canvas.height);
                    context.drawImage(image, 0, 0, canvas.width, canvas.height);
                    return canvas.toDataURL('image/jpeg', .85).split(',')[1];
                }''', encoded)
    data = base64.b64decode(result, validate=True)
    verify_jpeg(data)
    return data


def sanitize(staging, photos, placeholders):
    from playwright.sync_api import sync_playwright
    check_layout(photos)
    hashes = placeholder_hashes(placeholders)
    # Validate retained JPEGs without recompressing them.
    selected = [n for n in NAMES if (staging / f'{n}.jpg').is_file()]
    clean = json.loads((photos / '.clean.json').read_text()) if (photos / '.clean.json').exists() else {}
    if not isinstance(clean, dict):
        raise ValueError('Invalid .clean.json')
    for name in NAMES:
        if name not in selected:
            path = photos / f'{name}.jpg'
            verify_jpeg(path.read_bytes())
            if digest(path) != clean.get(path.name):
                raise ValueError(f'{name}: SHA-256 mismatch')
            reject_placeholder(digest(path), hashes)
    outputs = {}
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        try:
            page = browser.new_page()
            for name in selected:
                source = staging / f'{name}.jpg'
                reject_placeholder(digest(source), hashes)
                data = sanitized_bytes(page, source)
                reject_placeholder(hashlib.sha256(data).hexdigest(), hashes)
                outputs[f'{name}.jpg'] = data
        finally:
            browser.close()
    # No canonical writes until every output has passed placeholder/metadata checks.
    photos.mkdir(parents=True, exist_ok=True)
    # Keep replacements on the destination mount (rename across a Docker bind
    # mount would fail with EXDEV). This directory exists only after validation.
    with tempfile.TemporaryDirectory(dir=photos, prefix='.import-') as temporary:
        temporary = Path(temporary)
        for filename, data in outputs.items():
            (temporary / filename).write_bytes(data)
            clean[filename] = hashlib.sha256(data).hexdigest()
        clean = {f'{n}.jpg': clean[f'{n}.jpg'] for n in NAMES}
        (temporary / '.clean.json').write_text(json.dumps(clean, indent=2, sort_keys=True) + '\n')
        for filename in outputs:
            (temporary / filename).replace(photos / filename)
        (temporary / '.clean.json').replace(photos / '.clean.json')


def calculate_placeholder_hashes(root):
    from playwright.sync_api import sync_playwright
    hashes = {}
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        try:
            page = browser.new_page()
            for name in NAMES:
                source = root / f'{name}.jpg'
                hashes[name] = {'original': digest(source), 'imported': hashlib.sha256(sanitized_bytes(page, source)).hexdigest()}
        finally:
            browser.close()
    # stdout only: never write photos, hashes or clean records here.
    print(json.dumps(hashes, indent=2, sort_keys=True))


def verify(photos, placeholders):
    clean = validated_clean(photos)
    hashes = placeholder_hashes(placeholders)
    missing = [n for n in NAMES if f'{n}.jpg' not in clean]
    if missing:
        raise ValueError('Missing: ' + ', '.join(missing))
    for value in clean.values():
        reject_placeholder(value, hashes)
    print('P1/P1J/P3–P7: JPEG headers contain no APP1/Exif/GPS; SHA-256 matches .clean.json')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('check', 'prepare', 'sanitize', 'verify', 'placeholder-hashes', 'layout'))
    demo = Path(__file__).resolve().parents[1]
    container = demo == Path('/')
    parser.add_argument('--photos', type=Path, default=Path('/photos') if container else demo / 'photos')
    parser.add_argument('--inbox', type=Path, default=demo / 'photos-inbox')
    parser.add_argument('--placeholders', type=Path, default=Path('/placeholders') if container else demo / 'placeholders')
    parser.add_argument('--staging', type=Path, default=Path('/photo-input'))
    parser.add_argument('--archive', type=Path)
    args = parser.parse_args()
    try:
        if args.action == 'layout':
            check_layout(args.photos)
        elif args.action == 'placeholder-hashes':
            calculate_placeholder_hashes(args.placeholders)
        elif args.action == 'check':
            selected = originals(args.inbox, args.photos, args.placeholders)
            print(','.join(selected))
        elif args.action == 'prepare':
            if args.archive is None:
                parser.error('prepare requires --archive')
            prepare(args.inbox, args.photos, args.archive, args.staging, args.placeholders)
        elif args.action == 'sanitize':
            sanitize(args.staging, args.photos, args.placeholders)
        else:
            verify(args.photos, args.placeholders)
    except (OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError) as error:
        parser.exit(1, f'Photo import failed: {error}\n')


if __name__ == '__main__':
    main()
