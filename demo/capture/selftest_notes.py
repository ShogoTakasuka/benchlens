"""Host-only language/7-photo import checks; temporary fixtures, no image generation."""
import copy
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

from helpers import CaptureContext
from notes import load_notes, text_for, split_notebook, normalized_note_date
import photo_import as photos
from strings import NOTE_P1, NOTE_P1J, STRINGS

HERE = Path(__file__).resolve().parent


class NotesImportTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(dir=HERE, prefix='.selftest-')
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.real = self.root / 'photos'
        self.placeholders = self.root / 'placeholders'
        self.inbox = self.root / 'photos-inbox'
        for folder in (self.real, self.placeholders, self.inbox):
            folder.mkdir()
        # Header-only parser fixtures, never decoded or presented as actual JPEGs.
        self.clean = {}
        self.hashes = {}
        for name in photos.NAMES:
            data = b'\xff\xd8\xff\xda' + name.encode() + b'\xff\xd9'
            (self.real / f'{name}.jpg').write_bytes(data)
            self.clean[f'{name}.jpg'] = hashlib.sha256(data).hexdigest()
            placeholder = b'placeholder fixture ' + name.encode()
            (self.placeholders / f'{name}.jpg').write_bytes(placeholder)
            self.hashes[name] = {'original': hashlib.sha256(placeholder).hexdigest(),
                                 'imported': hashlib.sha256(placeholder + b'sanitized').hexdigest()}
        self.save_clean()
        self.write(self.placeholders / 'sha256.json', self.hashes)
        self.notes = {}
        for name, lines in (('P1', NOTE_P1), ('P1J', NOTE_P1J)):
            self.notes[name] = {'sha256': self.clean[f'{name}.jpg'], 'lines': list(lines)}
        for name, title in (('P1', 'Precipitation of X/Y polymers'), ('P1J', 'X/Y ポリマーの析出')):
            self.notes[name].update(date='2026-12-01', title=title, sample_name='XY-50',
                                    question={'en': 'What is written on this label?',
                                              'ja': 'このラベルには何と書いてありますか?'})
        self.save_notes()
        placeholder_notes = copy.deepcopy(self.notes)
        for name, item in placeholder_notes.items():
            item['sha256'] = self.hashes[name]['imported']
        self.write(self.placeholders / 'notes.json', placeholder_notes)
        capture = self.root / 'capture'
        capture.mkdir()
        for filename in ('notes.py', 'photo_import.py', 'strings.py', 'ids.py', 'run.py', 'elab.py', 'make_notes.py'):
            shutil.copyfile(HERE / filename, capture / filename)
        for filename in ('common.sh', 'make-media.sh', 'swap-photos.sh'):
            shutil.copyfile(HERE.parent / filename, self.root / filename)
        (capture / 'scripts').mkdir()
        from ids import PHOTO_IDS
        for ident in PHOTO_IDS:
            (capture / 'scripts' / f'{ident}.py').write_text('')
        # Terminate immediately after host notes preflight; no Docker call is reachable.
        (self.root / 'app_tree.py').write_text('raise SystemExit(42)\n')
        (self.root / 'seed').mkdir()
        shutil.copyfile(HERE.parent / 'seed' / 'render.py', self.root / 'seed' / 'render.py')

    @staticmethod
    def write(path, data):
        path.write_text(json.dumps(data, ensure_ascii=False))

    def save_clean(self):
        self.write(self.real / '.clean.json', self.clean)

    def save_notes(self):
        self.write(self.real / 'notes.json', self.notes)

    def load(self, lang):
        return load_notes(lang, self.real, self.placeholders)

    def cli(self, script, *args):
        return subprocess.run([sys.executable, '-B', str(self.root / 'capture' / script), *args],
                              capture_output=True, text=True)

    def test_matching_languages_and_text(self):
        for lang, first in (('en', 'P1'), ('ja', 'P1J')):
            notes, preview = self.load(lang)
            self.assertFalse(preview)
            text = text_for(lang, notes)
            self.assertEqual(text['note_p1'], tuple(self.notes[first]['lines']))
            self.assertEqual(text['caption'], 'XY-50')
            self.assertEqual(text['ocr_p1_fragments'][0], self.notes[first]['title'])
            ctx = CaptureContext('', '', '', '', lang)
            self.assertEqual(ctx.note_photo('P1'), first)
            self.assertEqual(ctx.note_photo('P3'), 'P3')
            self.assertEqual(ctx.note_photo(first), first)

    def test_context_resolves_real_and_placeholder_page_by_language(self):
        def mapped_path(value):
            return {'/photos': self.real, '/placeholders': self.placeholders}.get(value, Path(value))
        with patch('notes.roots', return_value=(self.real, self.placeholders)), \
                patch('helpers.Path', side_effect=mapped_path):
            for lang, first in (('en', 'P1'), ('ja', 'P1J')):
                ctx = CaptureContext('', '', '', '', lang)
                self.assertEqual(ctx.photo(ctx.note_photo('P1')), self.real / f'{first}.jpg')
                self.assertEqual(ctx.used_photos, [{'name': first, 'source': 'real'}])
                self.assertEqual(ctx.text['note_p1'], tuple(self.notes[first]['lines']))
            (self.real / 'P1J.jpg').unlink()
            ctx = CaptureContext('', '', '', '', 'ja')
            self.assertEqual(ctx.photo(ctx.note_photo('P1')), self.placeholders / 'P1J.jpg')
            self.assertEqual(ctx.used_photos, [{'name': 'P1J', 'source': 'placeholder'}])
            self.notes['P1']['sha256'] = '0' * 64
            self.save_notes()
            self.assertEqual(ctx.photo(ctx.note_photo('P1')), self.placeholders / 'P1J.jpg')
            with self.assertRaisesRegex(ValueError, 'P1 の sha256 が一致しません'):
                CaptureContext('', '', '', '', 'en').photo('P1')

    def test_notes_mismatch_is_language_local(self):
        for lang, other, key, pair in (('en', 'ja', 'P1', 'P1'),
                                       ('ja', 'en', 'P1J', 'P1J')):
            with self.subTest(lang=lang):
                saved = self.notes[key]['sha256']
                self.notes[key]['sha256'] = '0' * 64
                self.save_notes()
                with self.assertRaisesRegex(ValueError, pair + ' の sha256 が一致しません'):
                    self.load(lang)
                self.assertFalse(self.load(other)[1])
                result = self.cli('notes.py', '--langs', other)
                self.assertEqual(result.returncode, 0, result.stderr)
                result = self.cli('notes.py', '--langs', lang)
                self.assertEqual(result.returncode, 1)
                self.notes[key]['sha256'] = saved
                self.save_notes()

    def test_cli_reports_both_languages_before_stopping(self):
        for key in ('P1', 'P1J'):
            self.notes[key]['sha256'] = '0' * 64
        self.save_notes()
        result = self.cli('notes.py', '--langs', 'en,ja')
        self.assertEqual(result.returncode, 1)
        self.assertIn('P1 の sha256 が一致しません', result.stderr)
        self.assertIn('P1J の sha256 が一致しません', result.stderr)

    def test_clean_mismatch_is_language_local(self):
        for lang, other, key in (('ja', 'en', 'P1J'), ('en', 'ja', 'P1')):
            path = self.real / f'{key}.jpg'
            saved = path.read_bytes()
            path.write_bytes(saved[:-2] + b'changed\xff\xd9')
            with self.assertRaisesRegex(ValueError, 'sha256 が一致しません'):
                self.load(lang)
            self.assertFalse(self.load(other)[1])
            path.write_bytes(saved)

    def test_language_local_placeholder_fallback_and_validation(self):
        (self.real / 'P1J.jpg').unlink()
        notes, preview = self.load('ja')
        self.assertTrue(preview)
        self.assertEqual(notes['P1J']['sha256'], self.hashes['P1J']['imported'])
        self.assertFalse(self.load('en')[1])
        notes['P1J']['sha256'] = '0' * 64
        self.write(self.placeholders / 'notes.json', notes)
        with self.assertRaisesRegex(ValueError, 'Placeholder notes hashes differ'):
            self.load('ja')

    def test_seven_required_cli_exit_one(self):
        (self.real / 'P1J.jpg').unlink()
        result = self.cli('photo_import.py', 'check', '--inbox', str(self.inbox))
        self.assertEqual(result.returncode, 1)
        self.assertIn('Missing: P1J', result.stderr)
        result = self.cli('photo_import.py', 'verify')
        self.assertEqual(result.returncode, 1)
        self.assertIn('Missing: P1J', result.stderr)

    def test_inbox_case_extensions_and_single_replacement(self):
        for filename in ('p1j.HEIC', 'P1j.JpG', 'p1J.JPEG'):
            path = self.inbox / filename
            path.write_bytes(b'original fixture')
            with patch.object(photos.shutil, 'which', return_value='/fixture/sips'):
                selected = photos.originals(self.inbox, self.real, self.placeholders)
            self.assertEqual(selected, {'P1J': path})
            path.unlink()
        self.assertEqual(photos.originals(self.inbox, self.real, self.placeholders), {})

    def test_layout_and_original_placeholder_rejection(self):
        photos.validated_clean(self.real)
        source = self.inbox / 'p1j.JPG'
        source.write_bytes((self.placeholders / 'P1J.jpg').read_bytes())
        with self.assertRaisesRegex(ValueError, '仮の写真'):
            photos.originals(self.inbox, self.real, self.placeholders)
        source.unlink()
        (self.real / 'P1J.HEIC').write_bytes(b'original')
        with self.assertRaisesRegex(ValueError, 'Unexpected files: P1J.HEIC'):
            photos.check_layout(self.real)

    def test_shell_preflight_language_and_swap_exit_codes(self):
        for lang, other, key in (('en', 'ja', 'P1'), ('ja', 'en', 'P1J')):
            saved = self.notes[key]['sha256']
            self.notes[key]['sha256'] = '0' * 64
            self.save_notes()
            def media(language):
                return subprocess.run(['bash', str(self.root / 'make-media.sh'), '--ids', 'upload',
                                       '--langs', language], capture_output=True, text=True)
            result = media(lang)
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertIn(f'{lang}:', result.stderr)
            self.assertEqual(media(other).returncode, 42)
            result = subprocess.run(['bash', str(self.root / 'swap-photos.sh')],
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 3, result.stderr)
            self.assertIn(f'{lang}:', result.stderr)
            self.assertIn('取り込み済み', result.stderr)
            self.notes[key]['sha256'] = saved
            self.save_notes()
        (self.real / 'P1J.jpg').unlink()
        result = subprocess.run(['bash', str(self.root / 'swap-photos.sh')],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn('Missing: P1J', result.stderr)

    def test_seed_uses_selected_notebook_verbatim(self):
        from html import escape
        import importlib.util
        from contextlib import redirect_stdout
        from io import StringIO
        spec = importlib.util.spec_from_file_location('seed_verify', HERE.parent / 'seed' / 'verify.py')
        verifier = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(verifier)
        env = self.root / 'fixture.env'
        env.write_text('DEMO_ELAB_PASSWORD=fixture\nDEMO_API_KEY=fixture\nDEMO_SAMPLE_PASSWORD=fixture\n')
        original_notes = copy.deepcopy(self.notes)
        cases = [(lang, first, count, separator)
                 for lang, first in (('en', 'P1'), ('ja', 'P1J'))
                 for count in (10, 11) for separator in ('-', '/')]
        for lang, first, count, separator in cases:
            self.notes = copy.deepcopy(original_notes)
            self.notes[first]['lines'][5] = separator.join(('2026', '12', '02'))
            if count == 10:
                self.notes[first]['lines'].pop(2)
            self.save_notes()
            target = self.root / f'seed-{lang}.json'
            result = subprocess.run([sys.executable, '-B', str(self.root / 'seed' / 'render.py'),
                                     str(env), str(target), lang], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            team = json.loads(target.read_text())['teams'][0]
            self.assertEqual([c['name'] for c in team['experiments_categories']],
                             list(STRINGS[lang]['categories']))
            experiments = team['experiments']
            self.assertEqual([e['category'] for e in experiments],
                             [STRINGS[lang]['categories'][i] for i in (0, 1, 0, 1)])
            body = experiments[1]['body']
            for line in self.notes[first]['lines']:
                self.assertIn(f'<p>{escape(line)}</p>', body)
            procedure, results = text_for(lang, self.notes)['headings']
            before, after = body.split(f'<h2>{results}</h2>')
            self.assertIn(f'<h2>{procedure}</h2>', before)
            for line in split_notebook(self.notes[first]['lines'])[0]:
                self.assertIn(f'<p>{escape(line)}</p>', before)
                self.assertNotIn(f'<p>{escape(line)}</p>', after)
            for line in split_notebook(self.notes[first]['lines'])[1]:
                self.assertIn(f'<p>{escape(line)}</p>', after)
                self.assertNotIn(f'<p>{escape(line)}</p>', before)

            details = {n: dict(experiment, id=n, userid=1 if n <= 2 else 2,
                               category=101 if n in (1, 3) else '202') for n, experiment in enumerate(experiments, 1)}
            def fake_get(path):
                if path == 'teams/current/experiments_categories':
                    return [{'id': i, 'title': title} for i, title in
                            zip((101, 202), STRINGS[lang]['categories'])]
                if path == 'users/me':
                    return {'userid': 1}
                if path == 'users/2':
                    return {'firstname': 'Demo', 'lastname': 'User B', 'email': 'demo-b@example.org'}
                if path == 'experiments?limit=100':
                    return list(reversed(list(details.values())))
                return details[int(path.split('/')[-1])]
            with patch.object(verifier, 'get', side_effect=fake_get), \
                    patch.object(verifier, 'load_notes', return_value=(self.notes, False)), \
                    patch.object(sys, 'argv', ['verify.py', lang]), redirect_stdout(StringIO()):
                verifier.verify()
                # Reject null, wrong category, wrong title and the other language.
                for field, bad_value in (('category', None), ('category', 202),
                                         ('category_title', '101'),
                                         ('category_title', STRINGS['ja' if lang == 'en' else 'en']['categories'][0])):
                    original = details[1].copy()
                    details[1][field] = bad_value
                    with self.assertRaisesRegex(ValueError, 'category'):
                        verifier.verify()
                    details[1] = original
                # A missing final Next line must fail verification.
                details[2]['body'] = body.replace(f'<p>{escape(self.notes[first]["lines"][-1])}</p>', '')
                with self.assertRaisesRegex(ValueError, 'verbatim'):
                    verifier.verify()
                # Keep all notebook paragraphs in order but move Results above the second notebook line.
                marker = f'<h2>{results}</h2>'
                details[2]['body'] = body.replace(marker, '').replace(
                    f'<p>{escape(self.notes[first]["lines"][1])}</p>',
                    marker + f'<p>{escape(self.notes[first]["lines"][1])}</p>')
                with self.assertRaisesRegex(ValueError, 'split notebook lines'):
                    verifier.verify()

    def test_seed_rejects_missing_date_only_line(self):
        env = self.root / 'fixture.env'
        env.write_text('DEMO_ELAB_PASSWORD=fixture\nDEMO_API_KEY=fixture\nDEMO_SAMPLE_PASSWORD=fixture\n')
        for lang, first in (('en', 'P1'), ('ja', 'P1J')):
            self.notes[first]['lines'][5] = 'Results (2026-12-02)'
            self.save_notes()
            target = self.root / f'missing-date-{lang}.json'
            result = subprocess.run([sys.executable, '-B', str(self.root / 'seed/render.py'),
                                     str(env), str(target), lang], capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('Missing date-only', result.stderr)
            self.assertFalse(target.exists())

    def test_sanitized_placeholder_rejected_before_writes(self):
        staging = self.root / 'staging'
        staging.mkdir()
        (staging / 'P1J.jpg').write_bytes(b'new input fixture')
        output = b'placeholder fixture P1Jsanitized'
        before = {p.name: p.read_bytes() for p in self.real.iterdir()}
        browser = types.SimpleNamespace(new_page=lambda: object(), close=lambda: None)
        pw = types.SimpleNamespace(chromium=types.SimpleNamespace(launch=lambda: browser))
        manager = unittest.mock.MagicMock()
        manager.__enter__.return_value = pw
        fake = types.ModuleType('playwright.sync_api')
        fake.sync_playwright = lambda: manager
        with patch.dict(sys.modules, {'playwright': types.ModuleType('playwright'), 'playwright.sync_api': fake}), \
                patch.object(photos, 'sanitized_bytes', return_value=output):
            with self.assertRaisesRegex(ValueError, '仮の写真'):
                photos.sanitize(staging, self.real, self.placeholders)
        self.assertEqual(before, {p.name: p.read_bytes() for p in self.real.iterdir()})


    def test_placeholder_text_matches_strings_and_readme(self):
        import re
        readme = (HERE.parent / 'README.md').read_text()
        template = json.loads(re.search(r'```json\n(.*?)\n```', readme, re.S)[1])
        saved = json.loads((HERE.parent / 'placeholders' / 'notes.json').read_text())
        for name, lines, heading in (('P1', NOTE_P1, 'Result'), ('P1J', NOTE_P1J, '結果')):
            with self.subTest(name=name):
                expected = list(lines)
                self.assertEqual(len(expected), 11)
                self.assertTrue(any(re.fullmatch(r'\d{4}[-/]\d{2}[-/]\d{2}', line)
                                    for line in expected))
                self.assertIn(heading, expected)
                self.assertEqual(saved[name]['lines'], expected)
                self.assertEqual(template[name]['lines'], expected)

    def test_all_drawn_lines_fit_on_notebook_page(self):
        # Exercise the SVG drawing function without importing Playwright or rendering images.
        import ast
        from html import escape
        import random
        import unicodedata
        import xml.etree.ElementTree as ET
        source = ast.parse((HERE.parent / 'placeholders' / 'make_placeholders.py').read_text())
        function = next(node for node in source.body if isinstance(node, ast.FunctionDef)
                        and node.name == 'notebook')
        namespace = dict(rng=random.Random(701), escape=escape, unicodedata=unicodedata)
        exec(compile(ast.Module(body=[function], type_ignores=[]), '<notebook>', 'exec'), namespace)
        for japanese, lines in ((japanese, lines if count == 11 else lines[:2] + lines[3:])
                                for japanese, lines in ((False, NOTE_P1), (True, NOTE_P1J))
                                for count in (10, 11)):
            art = namespace['notebook'](lines, japanese=japanese)
            nodes = ET.fromstring('<svg>' + art + '</svg>').findall('text')
            self.assertEqual([node.text for node in nodes], list(lines))
            self.assertEqual(len(nodes), len(lines))
            for node, line in zip(nodes, lines):
                x, y, size = (float(node.attrib[key]) for key in ('x', 'y', 'font-size'))
                units = sum(1 if unicodedata.east_asian_width(c) in ('W', 'F') else .62 for c in line)
                self.assertGreater(x - size, 10)
                self.assertLess(x + units * size + len(line) * .05 + size, 230)
                self.assertGreater(y - size, 10)
                self.assertLess(y + size, 302)  # SAMPLE mark starts here.
            with self.assertRaisesRegex(ValueError, 'at least 5'):
                namespace['notebook'](lines[:4], japanese=japanese)

    def test_generated_notes_have_two_complete_pages(self):
        result = self.cli('make_notes.py', '--placeholders')
        self.assertEqual(result.returncode, 0, result.stderr)
        generated = json.loads((self.placeholders / 'notes.json').read_text())
        self.assertEqual(set(generated), {'P1', 'P1J'})
        for lang, name in (('en', 'P1'), ('ja', 'P1J')):
            self.assertEqual(generated[name]['lines'], self.notes[name]['lines'])
            self.assertEqual(len(generated[name]['lines']), 11)
            self.assertEqual(generated[name]['sha256'], self.hashes[name]['imported'])
            self.assertEqual(set(generated[name]),
                             {'sha256', 'lines', 'date', 'title', 'sample_name', 'question'})
            self.assertEqual(generated[name]['date'], '2026-12-01')
            self.assertEqual(generated[name]['sample_name'], 'XY-50')

    def test_invalid_notes_shape_and_line_count(self):
        for lang, name in (('en', 'P1'), ('ja', 'P1J')):
            for count in (0, 1, 4):
                broken = copy.deepcopy(self.notes)
                broken[name]['lines'] = ['fixture'] * count
                self.write(self.real / 'notes.json', broken)
                with self.assertRaisesRegex(ValueError, 'at least 5'):
                    self.load(lang)
                self.assertFalse(self.load('ja' if lang == 'en' else 'en')[1])
        for keys in ({'P1': self.notes['P1']}, dict(self.notes, P8={})):
            self.write(self.real / 'notes.json', keys)
            with self.assertRaisesRegex(ValueError, 'exactly P1 and P1J'):
                self.load('en')

    def test_line_counts_and_nonempty_validation(self):
        for lang, name in (('en', 'P1'), ('ja', 'P1J')):
            for count in (5, 10, 11, 12):
                notes = copy.deepcopy(self.notes)
                notes[name]['lines'] = ['fixture'] * count
                self.write(self.real / 'notes.json', notes)
                self.assertEqual(len(self.load(lang)[0][name]['lines']), count)
            for bad in ('', '   ', None, 3):
                notes[name]['lines'][2] = bad
                self.write(self.real / 'notes.json', notes)
                with self.assertRaisesRegex(ValueError, 'nonempty'):
                    self.load(lang)

    def test_content_based_split_and_normalized_date(self):
        for lines in (NOTE_P1, NOTE_P1J):
            self.assertEqual(len(lines), 11)
            self.assertEqual(normalized_note_date(lines), '2026-12-01')
            for date in ('2026/12/02', '2026-12-02', '2026-12-02  '):
                for count in (10, 11):
                    page = list(lines)
                    page[5] = date
                    if count == 10:
                        page.pop(2)
                    before, after = split_notebook(page)
                    self.assertEqual(after[0], date)
                    self.assertEqual(before + after, page)
                    self.assertEqual(len(before), count - 6)
                # The first date-only line wins, even if more follow.
                page = [lines[0], date, 'Result', '2026-12-03']
                self.assertEqual(split_notebook(page), (page[:1], page[1:]))
            for date in ('Result (2026-12-02)', '結果 (2026/12/02)', ' 2026-12-02'):
                page = list(lines)
                page[5] = date
                with self.assertRaisesRegex(ValueError, 'Missing date-only'):
                    split_notebook(page)
            with self.assertRaisesRegex(ValueError, 'Missing date-only'):
                split_notebook(['2026-12-01', 'Result'])
        with self.assertRaisesRegex(ValueError, 'first notebook line'):
            normalized_note_date(['no date'])

    def test_ocr_matches_notes_order_and_exact_date_separators(self):
        import photo_scenes
        for lang, name in (('en', 'P1'), ('ja', 'P1J')):
            text = text_for(lang, self.notes)
            canonical = text['note_p1']
            for body in ('\n'.join(canonical), '\n'.join(reversed(canonical)),
                         '\n'.join(canonical).replace('0.41', '0.4l')):
                with self.subTest(lang=lang, body=body):
                    changes = photo_scenes.ocr_changes(
                        text['note_title'], normalized_note_date(canonical), body, text)
                    corrected = photo_scenes.apply_ocr_changes(
                        body, [c[1:] for c in changes if c[0] == 2])
                    photo_scenes.verify_ocr_body(corrected, canonical)
                    self.assertLessEqual(len(changes), 12)

    def test_all_seven_names_extensions_duplicates_and_unsupported(self):
        self.assertEqual(photos.NAMES, ('P1', 'P1J', 'P3', 'P4', 'P5', 'P6', 'P7'))
        for name in photos.NAMES:
            for extension in ('hEiC', 'JpG', 'jPeG'):
                path = self.inbox / f'{name.lower()}.{extension}'
                path.write_bytes(b'original fixture')
                with patch.object(photos.shutil, 'which', return_value='/fixture/sips'):
                    self.assertEqual(photos.originals(self.inbox, self.real, self.placeholders), {name: path})
                duplicate = self.inbox / f'{name}.jpeg' if extension == 'hEiC' else self.inbox / f'{name}.heic'
                duplicate.write_bytes(b'another original fixture')
                with self.assertRaisesRegex(ValueError, 'duplicate numbers: ' + name):
                    photos.originals(self.inbox, self.real, self.placeholders)
                duplicate.unlink()
                path.unlink()
        unexpected = self.inbox / 'P8.jpg'
        unexpected.write_bytes(b'never decode this input')
        with self.assertRaisesRegex(ValueError, 'Unsupported photo number'):
            photos.originals(self.inbox, self.real, self.placeholders)

    def test_every_missing_number_reported_without_writes(self):
        for name in photos.NAMES:
            (self.real / f'{name}.jpg').unlink()
        before = {p.name: p.read_bytes() for p in self.real.iterdir()}
        with self.assertRaisesRegex(ValueError, 'Missing: P1, P1J, P3, P4, P5, P6, P7'):
            photos.originals(self.inbox, self.real, self.placeholders)
        self.assertEqual(before, {p.name: p.read_bytes() for p in self.real.iterdir()})

    def test_all_seven_placeholder_hash_pairs_are_rejected(self):
        for name in photos.NAMES:
            for kind in ('original', 'imported'):
                with self.assertRaisesRegex(ValueError, '仮の写真'):
                    photos.reject_placeholder(self.hashes[name][kind], self.hashes)


if __name__ == '__main__':
    unittest.main()
