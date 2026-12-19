"""Host-only OCR planning, exact verification and real-input adapter checks."""
import types
import unittest
from unittest.mock import Mock, patch

import photo_scenes as scenes
from notes import text_for
from strings import NOTE_P1, NOTE_P1J


def transcription(lang):
    japanese = lang == 'ja'
    return text_for(lang, {'P1J' if japanese else 'P1': {
        'lines': NOTE_P1J if japanese else NOTE_P1,
        'title': 'X/Y ポリマーの析出' if japanese else 'Precipitation of X/Y polymers',
        'date': '2026-12-01', 'sample_name': 'XY-50',
        'question': {'en': 'Question', 'ja': '質問'},
    }})


class OCRTests(unittest.TestCase):
    def setUp(self):
        self.text = transcription('ja')
        self.date = '2026-12-01'

    def plan(self, body, title=None, date=None, text=None):
        text = self.text if text is None else text
        return scenes.ocr_changes(text['note_title'] if title is None else title,
                                  self.date if date is None else date, body, text)

    def corrected(self, body, changes):
        return scenes.apply_ocr_changes(body, [c[1:] for c in changes if c[0] == 2])

    def measured_body(self):
        return '\n'.join(NOTE_P1J).replace(
            'ろ過し、40 °C で 12 時間真空乾燥', '3 越し、40℃ で 12 時間還流').replace(
            '粉末、小さな', '粉末。小さな').replace(
            '次: NMR で組成を確認', '注: NMR で組成を 確認').replace(
            'THF 5 mL', 'THF 5mL').replace('撹拌', '攪拌')

    def test_measured_japanese_misreadings_all_corrected(self):
        body = self.measured_body()
        changes = self.plan(body, title='XY-50 の合成', date='2026/12/01')
        self.assertGreater(len(changes), 3)
        self.assertLessEqual(len(changes), 12)
        self.assertEqual(changes[:2], [(0, 0, 9, self.text['note_title']),
                                       (1, 0, 10, self.date)])
        self.assertEqual(self.corrected(body, changes), '\n'.join(NOTE_P1J))
        scenes.verify_ocr_body(self.corrected(body, changes), NOTE_P1J)

    def test_english_methanal_is_one_word_edit(self):
        text = transcription('en')
        body = '\n'.join(NOTE_P1).replace('methanol', 'methanal')
        changes = self.plan(body, text=text)
        self.assertEqual(len(changes), 1)
        self.assertEqual(changes[0][3], 'methanol')
        self.assertEqual(self.corrected(body, changes), '\n'.join(NOTE_P1))
        self.assertEqual(self.plan('\n'.join(NOTE_P1), text=text), [])

    def test_word_edit_or_whole_line_decision(self):
        for source, target, count in (
                ('Drop into methanal 50 mL, stirring', NOTE_P1[3], 1),
                ('a B c D e F g', 'a b c d e f g', 3),
                ('a B c D e F g H i', 'a b c d e f g h i', 1),
                ('THF  5 mL', 'THF 5 mL', 1),
                ('Drop methanol', 'Drop into methanol', 1),
                ('Drop into extra methanol', 'Drop into methanol', 1)):
            with self.subTest(source=source):
                changes = scenes.ocr_word_changes(source, target)
                self.assertEqual(len(changes), count)
                self.assertEqual(scenes.apply_ocr_changes(source, changes), target)
        self.assertEqual(scenes.ocr_word_changes('a B c D e F g H i', 'a b c d e f g h i'),
                         [(0, 17, 'a b c d e f g h i')])

    def test_alignment_uses_order_with_repeated_similar_lines(self):
        values = ['Homo-X: powder', 'Homo-X: powder', 'XY-50: flakes']
        notes = ['Homo-X: powder', 'Homo-Y: powder', 'XY-50: flakes']
        self.assertEqual(scenes.align_ocr_lines(values, notes), [(0, 0), (1, 1), (2, 2)])
        self.assertEqual(scenes.align_ocr_lines(['nonsense'] * 3, notes),
                         [(0, 0), (1, 1), (2, 2)])
        # Similarity keeps exact later lines aligned across a missing line.
        self.assertEqual(scenes.align_ocr_lines(list(NOTE_P1J[:2] + NOTE_P1J[3:]), NOTE_P1J),
                         [(0, 0), (1, 1), (None, 2)] + [(i - 1, i) for i in range(3, 11)])

    def test_missing_extra_blank_and_unreadable_lines(self):
        base = list(NOTE_P1J)
        variants = ['', '\n\n', '\n'.join(base[2:]), '\n'.join(base[:-2]),
                    '\n'.join(base[:2] + base[3:]),
                    '\n'.join(base[:2] + ['余計な行', '余計な行'] + base[2:]),
                    '\n'.join(base + ['余計な行']),
                    '\n'.join(base[:2] + ['判読不能'] + base[3:]),
                    '\r\n\r\n'.join(base) + '\r\n']
        for body in variants:
            with self.subTest(body=body):
                corrected = self.corrected(body, self.plan(body))
                scenes.verify_ocr_body(corrected, NOTE_P1J)

    def test_budget_allows_twelve_then_fails_instead_of_truncating(self):
        canonical = [NOTE_P1J[0]] + [f'line {i}' for i in range(12)]
        text = dict(self.text, note_p1=canonical)
        body = '\n'.join(canonical).replace('line', 'LINE')
        changes = self.plan(body, text=text)
        self.assertEqual(len(changes), 12)
        scenes.verify_ocr_body(self.corrected(body, changes), canonical)
        with self.assertRaisesRegex(RuntimeError, 'limit 12'):
            self.plan(body, text=text, title='wrong title')
        # Three word changes per line stay word edits; no silent budget override.
        canonical = [NOTE_P1J[0]] + ['a b c d e f ' + str(i) for i in range(5)]
        body = '\n'.join(canonical).replace('b c d e f', 'B c D e F')
        with self.assertRaisesRegex(RuntimeError, 'limit 12'):
            self.plan(body, text=dict(self.text, note_p1=canonical))

    def test_final_verification_is_exact_and_reports_line(self):
        scenes.verify_ocr_body('\n\n'.join(NOTE_P1J) + '\n', NOTE_P1J)
        for body, line in ((self.measured_body(), 3), ('\n'.join(NOTE_P1J[:-1]), 11),
                           ('\n'.join(NOTE_P1J) + '\nextra', 12),
                           ('\n'.join(NOTE_P1J).replace('THF 5 mL', 'THF  5 mL'), 3)):
            with self.subTest(body=body):
                with self.assertRaisesRegex(RuntimeError, f'line {line}: got .*; expected '):
                    scenes.verify_ocr_body(body, NOTE_P1J)

    def card(self, values, *, drop_edits=False):
        areas = []
        for value in values:
            area = Mock()
            state = {'value': value, 'selection': (0, 0)}
            area.input_value.side_effect = lambda state=state: state['value']
            area.evaluate.side_effect = lambda script, selection, state=state: state.update(selection=selection)

            def type_text(text, delay=5, state=state):
                if drop_edits:
                    return
                raw = state['value'].encode('utf-16-le')
                start, end = state['selection']
                state['value'] = (raw[:start * 2].decode('utf-16-le') + text
                                  + raw[end * 2:].decode('utf-16-le'))
            area.press_sequentially.side_effect = type_text
            area.press.side_effect = lambda key, type_text=type_text: type_text('')
            areas.append(area)
        card, inputs, textareas = Mock(), Mock(), Mock()
        inputs.all.return_value = areas[:2]
        textareas.first = areas[2]
        card.locator.side_effect = lambda selector: inputs if selector == 'input[type="text"]' else textareas
        return card, areas

    def test_adapter_checks_readback_uses_5ms_and_no_waits_between_edits(self):
        for lang, body in (('ja', self.measured_body()),
                           ('en', '\n'.join(NOTE_P1).replace('methanol', 'methanal'))):
            text = transcription(lang)
            card, areas = self.card(['wrong title', '2026/12/01', body])
            page = Mock()
            with patch.object(scenes, 'scene') as scene, patch.object(scenes, 'tap') as tap:
                edits = scenes.correct_ocr(page, card, types.SimpleNamespace(text=text))
            self.assertLessEqual(edits, 12)
            tap.assert_not_called()
            page.wait_for_timeout.assert_not_called()
            scene.assert_called_once()
            for area in areas:
                for call in area.press_sequentially.call_args_list:
                    self.assertEqual(call.kwargs, {'delay': 5})
            scenes.verify_ocr_body(areas[2].input_value(), text['note_p1'])
            # The specified key delay leaves ample room for the other scenes.
            chars = sum(len(call.args[0]) for area in areas for call in area.press_sequentially.call_args_list)
            self.assertLess(chars * .005, 3)

    def test_adapter_fails_if_input_does_not_retain_edits(self):
        for values, message in (([self.text['note_title'], self.date, self.measured_body()], 'body line 3'),
                                (['wrong', self.date, '\n'.join(NOTE_P1J)], 'title'),
                                ([self.text['note_title'], 'wrong', '\n'.join(NOTE_P1J)], 'date')):
            card, _ = self.card(values, drop_edits=True)
            with patch.object(scenes, 'scene') as scene:
                with self.assertRaisesRegex(RuntimeError, message):
                    scenes.correct_ocr(Mock(), card, types.SimpleNamespace(text=self.text))
                scene.assert_not_called()

    def test_utf16_selection_with_non_bmp_character(self):
        text = dict(self.text, note_p1=[NOTE_P1J[0], '🧪 THF 5 mL'])
        card, areas = self.card([text['note_title'], self.date, NOTE_P1J[0] + '\n🧪 THF 5mL'])
        with patch.object(scenes, 'scene'):
            scenes.correct_ocr(Mock(), card, types.SimpleNamespace(text=text))
        scenes.verify_ocr_body(areas[2].input_value(), text['note_p1'])


if __name__ == '__main__':
    unittest.main()
