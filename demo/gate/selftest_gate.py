"""Host-only tests: python3 -B demo/gate/selftest_gate.py (no Docker)."""
import contextlib
import io
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import frame_gate
from frame_gate import (rules, confirmed_rules, consecutive_representatives,
                        frame_interval, select_expression, compressed_pts)


class FrameGateTests(unittest.TestCase):
    def test_a2_candidates_and_pixel_boundaries(self):
        for marker in frame_gate.UPLOADER_MARKERS:
            self.assertTrue(frame_gate.pixel_rule_candidate(marker))
            for selected in frame_gate.SELECTED_MARKERS:
                self.assertFalse(frame_gate.pixel_rule_candidate(marker + '\n' + selected))
        for text in ('', 'Show Attachments', 'Ask AI', 'Uploader'):
            self.assertFalse(frame_gate.pixel_rule_candidate(text))
        green = bytes((143, 171, 139))
        edge = bytes((129, 185, 125))
        outside = bytes((128, 171, 139))
        self.assertEqual(frame_gate.green_runs(green * 11), 0)
        self.assertEqual(frame_gate.green_runs(edge * 12), 1)
        self.assertEqual(frame_gate.green_runs(green * 12 + outside + green * 12), 2)
        self.assertEqual(frame_gate.green_runs(outside * 24), 0)
        with self.assertRaises(ValueError):
            frame_gate.green_runs(b'xx')

    def test_a2_eligibility_cache_and_failures(self):
        cache = {}
        path = Path('original.png')
        with patch.object(frame_gate, 'button_blocks', return_value=2) as blocks:
            for text in ('', 'Show Attachments', 'Select Images Selected: 1'):
                frame = {'ocr': text, 'failures': []}
                frame_gate.apply_pixel_rule(frame, path, 390, cache)
                self.assertEqual(frame['failures'], [])
            blocks.assert_not_called()
            for _ in range(2):
                # The real Japanese failure: all three button labels are unreadable.
                frame = {'ocr': '画像を追加: デモ実験 2\n画像を選択\n写真を撮る', 'failures': []}
                frame_gate.apply_pixel_rule(frame, path, 390, cache)
                self.assertEqual(frame['failures'], ['A2'])
                self.assertEqual(frame['a2_button_blocks'], 2)
            blocks.assert_called_once_with(path, 390)
        for count in (0, 1, 2, 3, 4):
            with patch.object(frame_gate, 'button_blocks', return_value=count):
                frame = {'ocr': 'Take Photo', 'failures': []}
                frame_gate.apply_pixel_rule(frame, path, 390, {})
                self.assertEqual(frame['failures'], ['A2'] if 0 < count < 3 else [])
        with patch.object(frame_gate, 'button_blocks') as blocks:
            frame = {'ocr': 'Take Photo', 'ocr_3x': 'Image Size', 'failures': []}
            frame_gate.apply_pixel_rule(frame, path, 390, {})
            blocks.assert_not_called()

    @unittest.skipUnless(shutil.which('ffmpeg'), 'needs host ffmpeg')
    def test_a2_calibration_pngs_and_real_gif_extraction(self):
        fixtures = Path(__file__).parent / 'fixtures'
        cases = [('en-crop-7-missing-ai', 2), ('en-crop-9-ai', 3),
                 ('ja-select-reorder-5-missing-ai', 2), ('ja-select-reorder-6-ai', 3)]
        with tempfile.TemporaryDirectory(dir=frame_gate.ROOT) as temporary:
            work = Path(temporary)
            for i, (name, count) in enumerate(cases):
                png = fixtures / (name + '.png')
                self.assertEqual(int.from_bytes(png.read_bytes()[16:20], 'big'), 390)
                self.assertEqual(frame_gate.button_blocks(png, 390), count, name)
                shutil.copy2(png, work / f'{i}.png')
            gif = work / 'calibration.gif'
            # Rebuild from frozen original GIF frames so recaptures cannot alter this test.
            frame_gate.run(['ffmpeg', '-v', 'error', '-framerate', '2', '-i', work / '%d.png',
                            '-filter_complex', 'split[a][b];[a]palettegen[p];[b][p]paletteuse',
                            '-loop', '0', gif])
            for i, (name, count) in enumerate(cases):
                extracted = work / f'extracted-{i}.png'
                frame_gate.run(['ffmpeg', '-v', 'error', '-i', gif,
                                '-vf', f'select=eq(n\\,{i})', '-frames:v', '1', extracted])
                frame = {'ocr': 'Select Images', 'failures': []}
                frame_gate.apply_pixel_rule(frame, extracted, 390, {})
                self.assertEqual(frame['a2_button_blocks'], count, name)
                self.assertEqual(frame['failures'], ['A2'] if count == 2 else [], name)

    @unittest.skipUnless(shutil.which('ffmpeg'), 'needs host ffmpeg')
    def test_inspection_adds_a2_after_ocr_on_original_pixels(self):
        fixture = Path(__file__).parent / 'fixtures/ja-select-reorder-5-missing-ai.png'
        record = {'gif': 'docs/media/ja/select-reorder.gif', 'lang': 'ja',
                  'name': 'select-reorder.gif', 'keys': ['ja-missing'] * 2,
                  'representatives': [0, 0], 'fps': 2, 'width': 390, 'durations': [.5] * 2}

        def prepare(path, work, number, known):
            shutil.copy2(fixture, work / 'ja-missing.png')
            return record

        texts = {'first': {'ja-missing': '画像を追加: デモ実験 2 画像を選択 写真を撮る'},
                 'second': {}, 'third': {}}
        with tempfile.TemporaryDirectory(dir=frame_gate.ROOT) as temporary:
            errors = []
            with patch.object(frame_gate, 'OUT', Path(temporary)), \
                    patch.object(frame_gate, 'prepare', side_effect=prepare), \
                    patch.object(frame_gate, 'ocr', return_value=texts), \
                    patch.object(frame_gate, 'button_blocks', wraps=frame_gate.button_blocks) as blocks:
                results = frame_gate.inspect_all([frame_gate.ROOT / record['gif']], errors)
            self.assertEqual(errors, [])
            self.assertEqual(blocks.call_count, 1)
            self.assertEqual([f['failures'] for f in results[0]['frames']], [['A2'], ['A2']])
            self.assertEqual([f['a2_button_blocks'] for f in results[0]['frames']], [2, 2])

    def test_measured_uploader_screens(self):
        for lang in ('en', 'ja'):
            self.assertEqual(rules('Show Note Content Show Attachments', lang, 'upload.gif', 30), [])
            self.assertEqual(rules('Show Note Content Place Images Ask AI about', lang, 'crop.gif', 7), [])
            for marker in ('Select Images', 'Take Photo', 'Add Images to',
                           '画像を選択', '写真を撮る', '画像を追加'):
                self.assertEqual(rules(marker + ' Show Note Content Place Images',
                                       lang, 'crop.gif', 7), ['A'])
                self.assertEqual(rules(marker + ' Show Note Content Ask AI about',
                                       lang, 'crop.gif', 7), [])

    def test_toggle_removal_and_loading(self):
        for toggle in ('EN 日本語', 'ENEN', 'EN EN 日本語 🧩', '🧩'):
            text = toggle + ' Loading...'
            self.assertEqual(frame_gate.content_length(text), 10)
            self.assertEqual(rules(text, 'en', 'ocr.gif', 1), ['D', 'E'])
            self.assertEqual(confirmed_rules(text, text, 'en', 'ocr.gif', index=1), ['D', 'E'])
        self.assertEqual(frame_gate.content_length('CONTENT English'), 14)
        for lang, loading in (('en', 'Loading...'), ('ja', '読み込み中')):
            for index in range(8):
                self.assertIn('E', rules(loading, lang, 'ocr.gif', index))
            self.assertNotIn('E', rules(loading, lang, 'ocr.gif', 8))
            for length in (39, 40):
                text = loading + 'x' * (length - len(loading))
                self.assertEqual('E' in rules(text, lang, 'ocr.gif', 7), length < 40)
            for name in ('api-key.gif', 'lazy-load.gif'):
                failures = rules('EN 日本語 ' + loading, lang, name, 1)
                self.assertNotIn('D', failures)
                self.assertNotIn('E', failures)
        self.assertEqual(confirmed_rules('Loading...', 'Experiment content',
                                         'en', 'ocr.gif', index=7), [])
        evaluated = frame_gate.evaluate_frame('Loading...', 'Loading...', '', 'en', 'ocr.gif', 7)
        self.assertEqual(evaluated['failures'], ['E'])
        self.assertEqual(evaluated['ocr_3x'], 'Loading...')

    def test_uploader(self):
        for label in ('Show Note Content', 'Show Attachments', 'Place Images',
                      'Place Images & Text', '本文を表示', '添付を表示',
                      '画像・テキストを配置', '画像・テキストを配', '画像・テキストを配\n置'):
            for lang in ('en', 'ja'):
                with self.subTest(label=label, lang=lang):
                    self.assertEqual(rules('Select Images ' + label, lang, 'crop.gif', 7), ['A'])
                    for ai in ('Ask AI about Images', 'OCR Note to Experiment', 'Compare / Classify',
                               '画像についてAIに質問', 'ノートOCRを実験に取込', '比較・分類・批評'):
                        self.assertEqual(rules('Select Images ' + label + '\n' + ai, lang, 'crop.gif', 7), [])
        self.assertEqual(rules('画像を選択 Show Note Content 比較', 'ja', 'crop.gif', 7), ['A'])
        actual = 'Take Photo Show Note Content / Show Attachments (0) / Place Images & Text'
        self.assertEqual(confirmed_rules(actual, actual, 'en', 'crop.gif', actual, 7), ['A'])

    def test_startup(self):
        for text in ('Loading BenchLens...', 'If this message persists, JavaScript may not be working.'):
            self.assertIn('B', rules(text, 'en', 'crop.gif'))
            self.assertIn('B', rules(text, 'en', 'crop.gif', 6))
        for text in ('Loading Bench', 'JavaScript may not', 'BenchLens...'):
            for i in range(6):
                self.assertIn('B', rules(text, 'en', 'crop.gif', i))
            self.assertNotIn('B', rules(text, 'en', 'crop.gif', 6))
            self.assertNotIn('B', rules(text, 'ja', 'crop.gif', 0))
        self.assertEqual(rules(' 読み込み中 … \n', 'ja', 'crop.gif', 7), ['C', 'E'])
        self.assertEqual(rules('読み込み中…', 'ja', 'lazy-load.gif'), [])
        self.assertEqual(rules('読み込み中…', 'en', 'crop.gif', 7), ['E'])
        self.assertEqual(rules('読み込み' + '字'*8, 'ja', 'crop.gif', 7), [])
        self.assertEqual(rules('Uploader BenchLens experiment content', 'ja', 'crop.gif'), [])

    def test_sparse_startup(self):
        for lang in ('en', 'ja'):
            for index in range(6):
                for text in ('', ' \n\t', 'x' * 14, '字 ' * 14):
                    self.assertEqual(rules(text, lang, 'crop.gif', index), ['D'])
            self.assertEqual(rules('x' * 15, lang, 'crop.gif'), [])
            self.assertEqual(rules('', lang, 'crop.gif', 6), [])
            for name in ('api-key.gif', 'lazy-load.gif', 'ai-off.gif', 'ai-off-disabled.gif',
                         'ai-off-enabled.png', 'upload-elabftw.png', 'upload-elabftw.gif'):
                self.assertEqual(rules('', lang, name), [])
        self.assertEqual(rules('読み込み中…', 'ja', 'crop.gif'), ['C', 'D', 'E'])
        self.assertEqual(confirmed_rules('', '', 'en', 'crop.gif'), ['D'])
        self.assertEqual(confirmed_rules('', 'Uploader meaningful content', 'en', 'crop.gif'), [])
        self.assertEqual(confirmed_rules('Loading BenchLens...', 'Loading BenchLens...',
                                         'en', 'crop.gif'), ['B', 'E'])

    def test_confirmation(self):
        label = 'Select Images Show Note Content'
        self.assertEqual(confirmed_rules(label, label + ' Ask AI', 'en', 'crop.gif', label, 7), [])
        self.assertEqual(confirmed_rules(label, label, 'en', 'crop.gif', label + ' Ask AI', 7), [])
        self.assertEqual(confirmed_rules(label, label, 'en', 'crop.gif', label, 7), ['A'])
        self.assertEqual(confirmed_rules('読み込み中…', '実験の本文と画像が表示されています',
                                         'ja', 'crop.gif', index=7), [])
        self.assertEqual(confirmed_rules('読み込み中…', '読み込み中…',
                                         'ja', 'crop.gif', index=7), ['C', 'E'])
        self.assertEqual(confirmed_rules('Loading BenchLens', '', 'en', 'crop.gif'), ['B'])

    def test_disagreement_is_per_frame_and_rule(self):
        shared = 'Select Images Show Note Content'
        early = frame_gate.evaluate_frame(shared, shared + ' Ask AI', '', 'en', 'crop.gif', 0)
        late = frame_gate.evaluate_frame(shared, shared + ' Ask AI', '', 'en', 'crop.gif', 7)
        self.assertTrue(early['disagrees_3x'])
        self.assertTrue(late['disagrees_3x'])
        self.assertEqual(early['failures'], [])
        self.assertFalse(frame_gate.evaluate_frame('', '', '', 'en', 'crop.gif', 0)['disagrees_3x'])
        self.assertFalse(frame_gate.evaluate_frame('', '', '', 'en', 'crop.gif', 6)['disagrees_3x'])
        # Even when both reads fail, different reasons count as a disagreement.
        changed = frame_gate.evaluate_frame('写真を撮る 本文を表示', '短い本文', '', 'ja', 'crop.gif', 0)
        self.assertTrue(changed['disagrees_3x'])
        self.assertEqual(changed['failures'], ['D'])

    def test_duplicates(self):
        self.assertEqual(consecutive_representatives([]), [])
        self.assertEqual(consecutive_representatives(['a', 'a', 'b', 'b', 'a']), [0, 0, 2, 2, 4])

    def test_clock(self):
        self.assertEqual(frame_interval(6, 10), (.6, .7))
        self.assertEqual(frame_interval(0, 4), (0, .25))
        with self.assertRaises(ValueError):
            frame_interval(1, 0)

    def test_select(self):
        self.assertEqual(select_expression([]), '1')
        self.assertEqual(select_expression([6, 0, 6]), 'not(between(n,0,0)+between(n,6,6))')
        self.assertEqual(select_expression([4, 2, 3, 8]), 'not(between(n,2,4)+between(n,8,8))')
        self.assertEqual(select_expression(range(10000)), 'not(between(n,0,9999))')
        self.assertEqual(select_expression([6], fps=10), 'not(gte(t,0.600000000)*lt(t,0.700000000))')
        self.assertEqual(compressed_pts([(0, .1), (.6, .7)]),
                         'PTS-(min(max(T-0.000000000,0),0.100000000)+min(max(T-0.600000000,0),0.100000000))/TB')

    def test_repair_expressions_have_at_most_sixteen_ranges(self):
        for count in (30, 300):
            bad = list(range(0, count * 2, 2))
            with self.assertRaises(ValueError):
                select_expression(bad)
            for fps in (None, 5):
                vf = frame_gate.repair_filters(bad, [.2] * (count * 2), fps=fps)
                # Check complete quoted expressions; commas inside functions are allowed.
                expressions = vf.split("'")[1::2]
                self.assertEqual(len(expressions), 2 * ((count + 15) // 16))
                for expression in expressions:
                    self.assertLessEqual(expression.count('+'), 15)
                    self.assertLess(len(expression), 1200)


class BatchGateTests(unittest.TestCase):
    def test_e_only_suspect_is_retried_at_frame_seven(self):
        records = [{'lang': 'en', 'name': 'ocr.gif',
                    'keys': ['en-ok'] * 7 + ['en-loading']}]
        calls = []
        with tempfile.TemporaryDirectory(dir=frame_gate.ROOT) as temporary:
            work = Path(temporary)
            (work / 'records.json').write_text(json.dumps(records))

            def xargs(command, *, stdin, check):
                scale = int(command[-1])
                keys = stdin.read().splitlines()
                calls.append((scale, keys))
                for key in keys:
                    (work / f'{key}-{scale}.txt').write_text(
                        'Loading...' if key == 'en-loading' else 'Normal experiment content')

            with patch.object(frame_gate.subprocess, 'run', side_effect=xargs):
                frame_gate.ocr_stages(work)
        self.assertEqual(calls, [(2, ['en-loading', 'en-ok']), (3, ['en-loading'])])

    def test_fix_repeats_after_new_failures_and_stops_after_three_passes(self):
        for clears in (True, False):
            with self.subTest(clears=clears), tempfile.TemporaryDirectory(dir=frame_gate.ROOT) as temporary:
                snapshots = [
                    [{'gif': 'en/one.gif', 'frames': [
                        {'frame': 0, 'failures': ['A2']},
                        {'frame': 1, 'failures': ['A']}]}],
                    [{'gif': 'en/one.gif', 'frames': [{'frame': 0, 'failures': ['E']}]}],
                    [{'gif': 'en/one.gif', 'frames': [{'frame': 0, 'failures': ['D']}]}],
                    [{'gif': 'en/one.gif', 'frames': [
                        {'frame': 0, 'failures': [] if clears else ['E']}]}],
                ]
                removed = []

                def fake_fix(path, result):
                    removed.append([f['frame'] for f in result['frames'] if f['failures']])

                out = Path(temporary)
                with patch.object(frame_gate, 'OUT', out), \
                        patch.object(frame_gate.sys, 'argv', ['frame_gate.py', '--fix', '--only', 'en/one.gif']), \
                        patch.object(frame_gate, 'inspect_all', side_effect=snapshots) as inspect, \
                        patch.object(frame_gate, 'fix', side_effect=fake_fix) as fix, \
                        contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(frame_gate.main(), 0 if clears else 1)
                self.assertEqual(fix.call_count, 3)
                self.assertEqual(inspect.call_count, 4)
                self.assertEqual(removed, [[0, 1], [0], [0]])
                report = json.loads((out / 'frame-gate.json').read_text())['gifs'][0]
                self.assertEqual(report['fix_passes'], 3)
                self.assertEqual(len(report['fix_history']), 3)
                self.assertEqual(len(report['before_fix']), 2)

    def test_stages_share_rules_and_retry_only_suspects(self):
        records = [
            {'lang': 'en', 'name': 'crop.gif', 'keys': ['en-a', 'en-b', 'en-a']},
            {'lang': 'ja', 'name': 'lazy-load.gif', 'keys': ['ja-shared', 'ja-lazy']},
            {'lang': 'ja', 'name': 'crop.gif', 'keys': ['ja-shared', 'ja-ok']},
        ]
        first = {'en-a': 'Select Images Place Images & Text', 'en-b': 'Loading BenchLens',
                 'ja-shared': '読み込み中…', 'ja-lazy': '読み込み中…', 'ja-ok': '正常な本文と実験の画像が表示されています'}
        calls = []
        with tempfile.TemporaryDirectory(dir=frame_gate.ROOT) as temporary:
            work = Path(temporary)
            (work / 'records.json').write_text(json.dumps(records))

            def xargs(command, *, stdin, check):
                self.assertEqual(command[:4], ['xargs', '-r', '-P', '8'])
                self.assertTrue(check)
                scale = int(command[-1])
                keys = stdin.read().splitlines()
                calls.append((scale, keys))
                for key in keys:
                    text = first[key]
                    (work / f'{key}-{scale}.txt').write_text(text)

            with patch.object(frame_gate.subprocess, 'run', side_effect=xargs):
                frame_gate.ocr_stages(work)
            self.assertEqual(calls, [(2, sorted(first)), (3, ['en-a', 'en-b', 'ja-shared']), (4, ['en-a'])])
            result = json.loads((work / 'ocr-results.json').read_text())
            self.assertEqual(result['first'], first)
            self.assertEqual(set(result['second']), {'en-a', 'en-b', 'ja-shared'})
            self.assertEqual(set(result['third']), {'en-a'})

    def test_sparse_retries_follow_each_frame_index(self):
        records = [
            {'lang': 'en', 'name': 'crop.gif', 'keys': ['en-blank'] * 8},
            {'lang': 'en', 'name': 'api-key.gif', 'keys': ['en-exempt']},
            {'lang': 'en', 'name': 'crop.gif', 'keys': ['en-clear'] * 6 + ['en-late']},
            {'lang': 'en', 'name': 'crop.gif', 'keys': ['en-resolved']},
        ]
        first = {'en-blank': '', 'en-exempt': '', 'en-clear': 'Normal experiment contents',
                 'en-late': '', 'en-resolved': 'Add Images to Show Attachments (0)'}
        calls = []
        with tempfile.TemporaryDirectory(dir=frame_gate.ROOT) as temporary:
            work = Path(temporary)
            (work / 'records.json').write_text(json.dumps(records))

            def xargs(command, *, stdin, check):
                scale = int(command[-1])
                keys = stdin.read().splitlines()
                calls.append((scale, keys))
                for key in keys:
                    text = first[key] if scale == 2 or key != 'en-resolved' else 'Show Attachments Ask AI'
                    (work / f'{key}-{scale}.txt').write_text(text)

            with patch.object(frame_gate.subprocess, 'run', side_effect=xargs):
                frame_gate.ocr_stages(work)
            self.assertEqual(calls, [(2, sorted(first)), (3, ['en-blank', 'en-resolved'])])
            result = json.loads((work / 'ocr-results.json').read_text())
            self.assertEqual(result['third'], {})
            # Shared blank pixels fail only in the first six frames.
            for i in range(8):
                self.assertEqual(frame_gate.evaluate_frame('', '', '', 'en', 'crop.gif', i)['failures'],
                                 ['D'] if i < 6 else [])

    def test_single_container_script(self):
        with tempfile.TemporaryDirectory(dir=frame_gate.ROOT) as temporary:
            work = Path(temporary)

            def fake_docker(command, **kwargs):
                self.assertEqual(command[:3], ['docker', 'run', '--rm'])
                self.assertIs(kwargs['stderr'], frame_gate.sys.stderr)
                (work / 'ocr-results.json').write_text('{"first": {}, "second": {}}')

            with patch.object(frame_gate.subprocess, 'run', side_effect=fake_docker) as docker:
                self.assertEqual(frame_gate.ocr(work, []), {'first': {}, 'second': {}})
            self.assertEqual(docker.call_count, 1)
            script = (work / 'ocr.sh').read_text()
            self.assertEqual(script.count('apt-get install'), 1)
            self.assertIn('export OMP_THREAD_LIMIT=1', script)
            self.assertIn('ocr_stages', script)
            subprocess.run(['bash', '-n', str(work / 'ocr.sh')], check=True)
            subprocess.run(['sh', '-n', str(work / 'ocr.sh')], check=True)
            compile((work / 'ocr-job.py').read_text(), 'ocr-job.py', 'exec')
            # The copied module must also import in the container's shallow /w layout.
            subprocess.run([frame_gate.sys.executable, '-B', '-c',
                            "import sys; sys.path.insert(0, sys.argv[1]); import frame_gate; "
                            "assert frame_gate.rules('Loading BenchLens', 'en', 'x.gif') == ['B', 'E']",
                            str(work / 'demo/gate')], cwd=work, check=True)

    def test_worker_language_scale_and_progress(self):
        with tempfile.TemporaryDirectory(dir=frame_gate.ROOT) as temporary:
            work = Path(temporary)
            (work / 'progress.txt').write_text('0 2')
            progress = io.StringIO()
            with patch.object(frame_gate, 'run') as run, contextlib.redirect_stderr(progress):
                frame_gate.ocr_job(work, 'ja-abc', 2)
                self.assertEqual(run.call_args.args[0][-4:], ['-l', 'jpn+eng', '--psm', '11'])
                self.assertEqual(run.call_count, 1)
                frame_gate.ocr_job(work, 'en-abc', 3)
                self.assertEqual(run.call_count, 3)
                self.assertIn('scale=iw*3:ih*3:flags=lanczos', run.call_args_list[1].args[0])
                self.assertIn('eng', run.call_args.args[0])
            self.assertIn('OCR 2x: 1/2', progress.getvalue())
            self.assertIn('OCR 3x: 2/2', progress.getvalue())
            (work / 'progress.txt').write_text('0 1')
            with patch.object(frame_gate, 'run') as run:
                frame_gate.ocr_job(work, 'en-abc', 4)
                self.assertIn('scale=iw*4:ih*4:flags=lanczos', run.call_args_list[0].args[0])

    def test_inspection_counts_disagreements_per_gif_not_per_unique_image(self):
        record = {'gif': 'docs/media/en/crop.gif', 'lang': 'en', 'name': 'crop.gif',
                  'keys': ['en-blank'] * 8, 'representatives': [0] * 8,
                  'fps': 2, 'width': 390, 'durations': [.5] * 8}
        texts = {'first': {'en-blank': ''}, 'second': {'en-blank': 'Uploader experiment content'},
                 'third': {}}
        with tempfile.TemporaryDirectory(dir=frame_gate.ROOT) as temporary:
            errors = []
            with patch.object(frame_gate, 'OUT', Path(temporary)), \
                    patch.object(frame_gate, 'prepare', return_value=record), \
                    patch.object(frame_gate, 'ocr', return_value=texts):
                results = frame_gate.inspect_all([frame_gate.ROOT / record['gif']], errors)
        self.assertEqual(errors, [])
        self.assertEqual(results[0]['disagreements_3x'], 6)
        self.assertEqual([f['disagrees_3x'] for f in results[0]['frames']], [True] * 6 + [False] * 2)
        self.assertTrue(all(not f['failures'] for f in results[0]['frames']))

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'needs host ffmpeg')
    def test_extract_deduplicate_and_restore_every_frame(self):
        with tempfile.TemporaryDirectory(dir=frame_gate.ROOT) as temporary:
            base = Path(temporary)
            for lang in ('en', 'ja'):
                (base / lang).mkdir()
            original = base / 'en/one.gif'
            subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i',
                            'color=c=red:s=32x24:r=5:d=1', '-loop', '0', str(original)], check=True)
            shutil.copy2(original, base / 'en/two.gif')
            shutil.copy2(original, base / 'ja/one.gif')

            def fake_ocr(work, records):
                keys = {key for record in records for key in record['keys']}
                self.assertEqual(len(keys), 2)  # Same pixels share OCR only within a language.
                self.assertEqual(len(list(work.glob('*-2.png'))), 2)
                return {'first': {key: 'normal experiment content' for key in keys}, 'second': {}}

            errors = []
            with patch.object(frame_gate, 'OUT', base), patch.object(frame_gate, 'ocr', side_effect=fake_ocr) as ocr:
                results = frame_gate.inspect_all(
                    [original, base / 'en/two.gif', base / 'ja/one.gif'], errors)
            self.assertEqual(errors, [])
            self.assertEqual(ocr.call_count, 1)
            self.assertEqual(len(results), 3)
            for result in results:
                self.assertEqual(len(result['frames']), 5)
                self.assertEqual([f['frame'] for f in result['frames']], list(range(5)))
                self.assertEqual([f['representative'] for f in result['frames']], [0] * 5)
                self.assertTrue(all(not f['failures'] for f in result['frames']))

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'needs host ffmpeg')
    def test_eighty_frames_with_thirty_failures_repair_on_host(self):
        with tempfile.TemporaryDirectory(dir=frame_gate.ROOT) as temporary:
            base = Path(temporary)
            media = base / 'preview/en'
            media.mkdir(parents=True)
            # Eighty distinct two-colour images keep palette comparisons exact.
            for i in range(80):
                row = bytes((0, 0, 255)) * (i + 1) + bytes((255, 0, 0)) * (389 - i)
                (base / f'frame-{i:03d}.ppm').write_bytes(b'P6\n390 24\n255\n' + row * 24)
            bad = set(range(0, 58, 2)) | {79}  # 30 separate ranges, including both ends.
            for variable in (False, True):
                with self.subTest(variable_timing=variable):
                    gif = media / f'many-{variable}.gif'
                    timing = (['-vf', 'setpts=(N+floor(N/2))/(5*TB)',
                               '-fps_mode', 'passthrough', '-final_delay', '40'] if variable else [])
                    frame_gate.run(['ffmpeg', '-v', 'error', '-framerate', '5', '-i',
                                    base / 'frame-%03d.ppm', *timing, '-loop', '0', gif])
                    mp4 = gif.with_suffix('.mp4')
                    if not variable:
                        frame_gate.run(['ffmpeg', '-v', 'error', '-i', gif,
                                        '-c:v', 'libx264', '-pix_fmt', 'yuv420p', mp4])
                    _, durations, fps = frame_gate.probe(gif)
                    hashes = frame_gate.pixel_hashes(gif)
                    self.assertEqual(len(durations), 80)
                    self.assertEqual(len(set(hashes)), 80)
                    if variable:
                        self.assertGreater(len(set(durations)), 1)
                    else:
                        work = base / 'extracted'
                        work.mkdir()
                        known = set()
                        with patch.object(frame_gate, 'run', wraps=frame_gate.run) as commands:
                            record = frame_gate.prepare(gif, work, 0, known)
                        self.assertEqual(len(known), 80)
                        self.assertEqual(len(list(work.glob('*-2.png'))), 80)
                        self.assertFalse((work / 'gif-0000').exists())
                        for key in record['keys']:
                            png = (work / f'{key}-2.png').read_bytes()
                            self.assertEqual(int.from_bytes(png[16:20], 'big'), 780)
                            self.assertEqual(int.from_bytes(png[20:24], 'big'), 48)
                        self.assertFalse(any('select=' in str(arg)
                                             for call in commands.call_args_list
                                             for arg in call.args[0]))
                    result = {'durations': durations, 'fps': fps,
                              'frames': [{'frame': i, 'failures': ['A2'] if i in bad else []}
                                         for i in range(80)]}
                    # This is the real --fix encoding/replacement path, with no OCR/Docker.
                    with patch.object(frame_gate, 'OUT', base):
                        frame_gate.fix(gif, result)
                    expected = [d for i, d in enumerate(durations) if i not in bad]
                    self.assertEqual(frame_gate.pixel_hashes(gif),
                                     [h for i, h in enumerate(hashes) if i not in bad])
                    for path in ([gif] if variable else [gif, mp4]):
                        stream, repaired, _ = frame_gate.probe(path)
                        self.assertEqual(len(repaired), 50)
                        self.assertAlmostEqual(float(stream['start_time']), 0, places=3)
                        self.assertAlmostEqual(sum(repaired), sum(expected), places=2)
                        for actual, wanted in zip(repaired, expected):
                            self.assertAlmostEqual(actual, wanted, places=2)

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'needs host ffmpeg')
    def test_fix_removes_leading_failures_and_starts_with_retained_content(self):
        with tempfile.TemporaryDirectory(dir=frame_gate.ROOT) as temporary:
            base = Path(temporary)
            media = base / 'preview/en'
            media.mkdir(parents=True)
            gif = media / 'crop.gif'
            mp4 = gif.with_suffix('.mp4')
            # Red represents startup; blue represents the meaningful Uploader screen.
            frame_gate.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i',
                            'color=c=red:s=390x40:r=2:d=2', '-f', 'lavfi', '-i',
                            'color=c=blue:s=390x40:r=2:d=6', '-filter_complex',
                            '[0:v][1:v]concat=n=2:v=1:a=0', '-loop', '0', gif])
            frame_gate.run(['ffmpeg', '-v', 'error', '-i', gif, '-c:v', 'libx264',
                            '-pix_fmt', 'yuv420p', mp4])
            _, durations, fps = frame_gate.probe(gif)
            hashes = frame_gate.pixel_hashes(gif)
            self.assertEqual(len(hashes), 16)
            self.assertNotEqual(hashes[0], hashes[4])
            result = {'durations': durations, 'fps': fps,
                      'frames': [{'frame': i, 'failures': ['D'] if i < 4 else []}
                                 for i in range(len(durations))]}
            with patch.object(frame_gate, 'OUT', base):
                frame_gate.fix(gif, result)
            self.assertEqual(frame_gate.pixel_hashes(gif), hashes[4:])
            for path in (gif, mp4):
                stream, repaired, _ = frame_gate.probe(path)
                self.assertAlmostEqual(float(stream['start_time']), 0, places=3)
                self.assertAlmostEqual(sum(repaired), 6, places=2)
                # The very first decoded frame is blue; no startup or blank lead-in.
                pixel = frame_gate.run(['ffmpeg', '-v', 'error', '-i', path,
                                        '-vf', 'scale=1:1', '-frames:v', '1',
                                        '-pix_fmt', 'rgb24', '-f', 'rawvideo', '-'])
                self.assertLess(pixel[0], 10)
                self.assertLess(pixel[1], 10)
                self.assertGreater(pixel[2], 240)
            backup = list((base / 'frame-gate-backup').glob('take-*'))
            self.assertEqual(len(backup), 1)
            self.assertEqual(frame_gate.pixel_hashes(backup[0] / gif.relative_to(frame_gate.ROOT)), hashes)

    def test_fix_rechecks_all_repaired_gifs_in_one_batch(self):
        before = [{'gif': f'en/{name}.gif', 'frames': [{'failures': ['A']}]}
                  for name in ('one', 'two')]
        after = [{'gif': item['gif'], 'frames': [{'failures': []}], 'disagreements_3x': 2} for item in before]
        with tempfile.TemporaryDirectory(dir=frame_gate.ROOT) as temporary:
            out = Path(temporary)
            argv = ['frame_gate.py', '--fix', '--only', 'en/one.gif', '--only', 'en/two.gif']
            with patch.object(frame_gate, 'OUT', out), patch.object(frame_gate.sys, 'argv', argv), \
                    patch.object(frame_gate, 'inspect_all', side_effect=[before, after]) as inspect, \
                    patch.object(frame_gate, 'fix') as fix, contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertEqual(frame_gate.main(), 0)
            self.assertEqual(fix.call_count, 2)
            for item in after:
                self.assertIn(item['gif'] + ': 3x OCR disagreements: 2 frames', output.getvalue())
            self.assertEqual(inspect.call_count, 2)
            self.assertEqual(inspect.call_args.args[0], [frame_gate.ROOT / item['gif'] for item in after])
            report = json.loads((out / 'frame-gate.json').read_text())
            self.assertTrue(all(item['fixed'] for item in report['gifs']))
            self.assertTrue(all(item['before_fix'][0]['failures'] == ['A'] for item in report['gifs']))


if __name__ == '__main__':
    unittest.main()
