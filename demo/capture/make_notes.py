"""Build approved placeholder notes from drawing text and sanitizer hashes.

The date field is the first-line date normalized to YYYY-MM-DD.
"""
import argparse
import json
from pathlib import Path
from strings import NOTE_P1, NOTE_P1J
from notes import normalized_note_date


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--placeholders', action='store_true', required=True)
    parser.parse_args()
    root = Path(__file__).resolve().parents[1] / 'placeholders'
    hashes = json.loads((root / 'sha256.json').read_text())
    notes = {name: {'sha256': hashes[name]['imported'], 'lines': list(lines)}
             for name, lines in [('P1', NOTE_P1), ('P1J', NOTE_P1J)]}
    notes['P1'].update(date=normalized_note_date(NOTE_P1), title='Precipitation of X/Y polymers', sample_name='XY-50',
                       question={'en': 'What is written on this label?', 'ja': 'このラベルには何と書いてありますか?'})
    notes['P1J'].update(date=normalized_note_date(NOTE_P1J), title='X/Y ポリマーの析出', sample_name='XY-50',
                         question=dict(notes['P1']['question']))
    (root / 'notes.json').write_text(json.dumps(notes, ensure_ascii=False, indent=2) + '\n')


if __name__ == '__main__':
    main()
