"""Read approved language-specific transcription; shared by host, seed and capture."""
import argparse
import json
from pathlib import Path
import re
import sys

NOTE_NAMES = {'en': ('P1',), 'ja': ('P1J',)}


def normalized_note_date(lines):
    """Normalize the date at the start of the first transcription line."""
    match = re.match(r'^(\d{4}[-/]\d{2}[-/]\d{2})(?=\s|$)', lines[0])
    if not match:
        raise ValueError('Expected a date at the start of the first notebook line')
    return match[1].replace('/', '-')


def split_notebook(lines):
    """Results begin at the first date-only line after the first line."""
    for index, line in enumerate(lines[1:], 1):
        if re.fullmatch(r'\d{4}[-/]\d{2}[-/]\d{2}\s*', line):
            return lines[:index], lines[index:]
    raise ValueError('Missing date-only results line in notebook')


def roots():
    demo = Path(__file__).resolve().parents[1]
    return (Path('/photos'), Path('/placeholders')) if demo == Path('/') else (demo / 'photos', demo / 'placeholders')


def load_notes(lang, photos=None, placeholders=None):
    names = NOTE_NAMES[lang]
    first, = names
    mismatch = f'ノートの文を書き起こして demo/photos/notes.json を更新してください({"・".join(names)} の sha256 が一致しません)'
    if photos is None:
        photos, placeholders = roots()
    from photo_import import validated_clean
    try:
        clean = validated_clean(photos, names)
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise ValueError(f'{lang}: {mismatch}: {error}') from error
    real = all(f'{name}.jpg' in clean for name in names)
    root = photos if real else placeholders
    path = root / 'notes.json'
    try:
        notes = json.loads(path.read_text())
        if not isinstance(notes, dict) or set(notes) != {'P1', 'P1J'}:
            raise ValueError('Expected exactly P1 and P1J keys')
        for name in names:
            item = notes[name]
            if not isinstance(item, dict) or not isinstance(item['sha256'], str) or not re.fullmatch('[0-9a-f]{64}', item['sha256']):
                raise ValueError('Invalid sha256; placeholders 未生成なら demo/make-placeholders.sh を実行してください')
            if not isinstance(item['lines'], list) or len(item['lines']) < 5 or not all(isinstance(s, str) and s.strip() for s in item['lines']):
                raise ValueError('Invalid lines (expected at least 5 nonempty lines)')
        for key in ('date', 'title', 'sample_name'):
            if not isinstance(notes[first][key], str) or not notes[first][key].strip():
                raise ValueError(f'Invalid {first}.{key}')
        questions = notes[first]['question']
        if not isinstance(questions, dict) or not all(isinstance(questions.get(language), str) and questions[language].strip() for language in ('en', 'ja')):
            raise ValueError(f'Invalid {first}.question (en/ja)')
        if real:
            if any(notes[name]['sha256'] != clean[f'{name}.jpg'] for name in names):
                raise ValueError(mismatch)
        else:
            hashes = json.loads((placeholders / 'sha256.json').read_text())
            if any(notes[name]['sha256'] != hashes[name]['imported'] for name in names):
                raise ValueError('Placeholder notes hashes differ; run demo/make-placeholders.sh')
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise ValueError(f'{lang}: {path}: {error}') from error
    return notes, not real


def text_for(lang, notes):
    from strings import STRINGS
    first, = NOTE_NAMES[lang]
    p1 = notes[first]
    return dict(STRINGS[lang], note_p1=tuple(p1['lines']),
                note_title=p1['title'], caption=p1['sample_name'],
                question=p1['question'][lang], ocr_p1_fragments=(p1['title'], p1['date']))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--langs', default='en,ja', help='en,ja (default: both)')
    args = parser.parse_args()
    langs = args.langs.split(',')
    if not langs or any(lang not in NOTE_NAMES for lang in langs):
        parser.error('Expected en, ja or en,ja')
    failed = False
    for lang in dict.fromkeys(langs):
        try:
            _, preview = load_notes(lang)
            print(f'{lang} notes: ' + ('preview' if preview else '/'.join(NOTE_NAMES[lang]) + ' SHA-256 OK'))
        except (OSError, ValueError, KeyError, TypeError) as error:
            print(str(error), file=sys.stderr)
            failed = True
    if failed:
        parser.exit(1)


if __name__ == '__main__':
    main()
