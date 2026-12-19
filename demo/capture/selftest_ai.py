"""HTML fixtures -> production JS decision function; Python/Node stdlib only.

Run: python3 -B demo/capture/selftest_ai.py (no Playwright or Docker).
The small HTML adapter covers the selectors used by ai_observer.js, not CSS layout.
"""
import json
from html.parser import HTMLParser
from pathlib import Path
import subprocess
import unittest
from unittest.mock import Mock, patch

from ai_timing import ai_missing_frames_removed, missing_frame_range
from export import normalize_cuts, retained_segments
from helpers import CaptureContext


class Node:
    def __init__(self, tag="", attrs=(), parent=None):
        self.tag, self.attrs, self.parent = tag, dict(attrs), parent
        self.children, self.text = [], ""

    def descendants(self):
        for child in self.children:
            yield child
            yield from child.descendants()

    def content(self):
        return self.text + "".join(child.content() for child in self.children)


class SampleDOM(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.root = self.current = Node()
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        node = Node(tag, attrs, self.current)
        self.current.children.append(node)
        if tag not in {"img", "input", "br", "hr", "meta", "link"}:
            self.current = node

    def handle_endtag(self, tag):
        node = self.current
        while node.parent:
            if node.tag == tag:
                self.current = node.parent
                return
            node = node.parent

    def handle_data(self, data):
        self.current.text += data


def check_html(html, url="http://benchlens:8081/", noai="http://benchlens-noai:8081"):
    """Pass a sample HTML string through the same decision function as capture."""
    snapshot = []
    for root in SampleDOM(html).root.descendants():
        if "uploader-container" not in root.attrs.get("class", "").split():
            continue
        nodes = list(root.descendants())
        snapshot.append({
            "select": next((n.content().strip() for n in nodes if n.tag == "label"
                            and n.attrs.get("for") == "fileInput"), None),
            "buttons": [n.content().strip() for n in nodes if n.tag == "button"],
            "captions": [[n.attrs["title"] for n in field.parent.descendants()
                          if n.tag == "button" and "title" in n.attrs]
                         for field in nodes if field.tag == "textarea" and
                         field.attrs.get("placeholder") in ("Comment (optional)", "コメント（任意）")],
        })
    script = ("const {checkDemoAiButtons} = require(process.argv[1]);"
              "let input=''; process.stdin.on('data', x => input+=x);"
              "process.stdin.on('end', () => console.log(JSON.stringify("
              "checkDemoAiButtons(...JSON.parse(input)))));")
    result = subprocess.run(["node", "-e", script, str(Path(__file__).with_name("ai_buttons.js"))],
                            input=json.dumps([snapshot, url, noai]), text=True,
                            capture_output=True, check=True)
    return json.loads(result.stdout)


def fixture(ja=False):
    select = "📁 画像を選択" if ja else "📁 Select Images"
    buttons = (["画像についてAIに質問", "ノートOCRを実験に取込", "比較・分類・批評"] if ja else
               ["Ask AI about Images", "OCR Note to Experiment", "Compare / Classify / Critique"])
    return ('<div class="uploader-container"><label for="fileInput">' + select + '</label>' +
            ''.join('<button>' + b + '</button>' for b in buttons) + '</div>')


def caption(html, ja=False, missing=None, busy=False):
    titles = (["AI: 短いコメント（1〜2文）", "AI: 長いコメント"] if ja else
              ["AI: short comment (1-2 sentences)", "AI: long comment"])
    field = '<div><img alt="Preview 0"><textarea placeholder="' + (
        'コメント（任意）' if ja else 'Comment (optional)') + '"></textarea>'
    field += ''.join('<button title="' + t + '">' + ('...' if busy else '🤖') + '</button>'
                     for i, t in enumerate(titles) if i != missing)
    return html[:-6] + field + '</div></div>'


class AiButtonsTest(unittest.TestCase):
    def test_present_both_languages(self):
        for ja in (False, True):
            self.assertEqual(check_html(fixture(ja)), {"checked": True, "missing": []})

    def test_each_workspace_button_missing(self):
        for ja in (False, True):
            html = fixture(ja)
            dom = SampleDOM(html)
            for button in (n for n in dom.root.descendants() if n.tag == 'button'):
                result = check_html(html.replace('<button>' + button.content() + '</button>', ''))
                self.assertFalse(result['checked'])
                self.assertEqual(len(result['missing']), 1)

    def test_disabled_origin_exempt(self):
        html = '<div class="uploader-container"><label for="fileInput">📁 Select Images</label></div>'
        self.assertEqual(check_html(html, 'http://benchlens-noai:8081/'),
                         {"checked": False, "missing": []})
        self.assertEqual(len(check_html(html)['missing']), 3)

    def test_no_uploader(self):
        self.assertEqual(check_html('<button>Login</button>'), {"checked": False, "missing": []})

    def test_caption_present_and_generating(self):
        for ja in (False, True):
            for busy in (False, True):
                self.assertEqual(check_html(caption(fixture(ja), ja, busy=busy)),
                                 {"checked": True, "missing": []})

    def test_each_caption_button_missing(self):
        for ja in (False, True):
            for missing in (0, 1):
                result = check_html(caption(fixture(ja), ja, missing=missing))
                self.assertFalse(result['checked'])
                self.assertEqual(len(result['missing']), 1)

    def test_each_selected_image_checked(self):
        html = caption(fixture())
        incomplete = caption(fixture(), missing=1)
        field = incomplete[incomplete.index('<div><img'): -6]
        self.assertTrue(check_html(html[:-6] + field + '</div>')['missing'])

    def test_other_textarea_is_not_caption(self):
        self.assertEqual(check_html(fixture()[:-6] + '<textarea></textarea></div>'),
                         {"checked": True, "missing": []})


class AiMissingFramesTest(unittest.TestCase):
    def test_missing_interval_inside_cut(self):
        self.assertTrue(ai_missing_frames_removed(
            [(102000, 103000)], 100, [(1.5, 3.5)]))

    def test_missing_interval_outside_cuts(self):
        for cuts in ([], [(2.2, 3)], [(2, 2.8)], [(2, 2.3), (2.7, 3)]):
            with self.subTest(cuts=cuts):
                self.assertFalse(ai_missing_frames_removed(
                    [(102000, 103000)], 100, cuts))

    def test_one_uncut_frame_fails_at_either_edge(self):
        interval = (100770, 100800)
        self.assertEqual(missing_frame_range(interval, 100), (17, 23))
        self.assertTrue(ai_missing_frames_removed([interval], 100, [(0.68, 0.92)]))
        for cut in ((0.72, 0.92), (0.68, 0.88)):
            self.assertFalse(ai_missing_frames_removed([interval], 100, [cut]))

    def test_uncertain_recorder_start_widens_range(self):
        interval = (100770, 100800)
        self.assertEqual(missing_frame_range(interval, 100, 100.09), (15, 23))
        self.assertFalse(ai_missing_frames_removed([interval], 100, [(0.68, 0.92)], 100.09))
        self.assertTrue(ai_missing_frames_removed([interval], 100, [(0.60, 0.92)], 100.09))


class NormalizeCutsTest(unittest.TestCase):
    def test_discard_reversed_empty_and_negative_cuts(self):
        self.assertEqual(normalize_cuts([
            (3, 2), (1, 1), (-3, -1), (-1, 0.5), (2, 3),
        ]), [(0, 0.5), (2, 3)])

    def test_merge_unsorted_overlapping_touching_and_close_cuts(self):
        cuts = [(3, 4), (1.5, 2.5), (1, 2), (2.5, 3), (4.019, 5)]
        normalized = normalize_cuts(cuts)
        self.assertEqual(normalized, [(1, 5)])
        self.assertEqual(normalize_cuts(normalized), normalized)
        self.assertEqual(retained_segments(6, normalized), [(0, 1), (5, 6)])

    def test_gap_at_threshold_is_retained(self):
        cuts = [(0, 0.5), (0.52, 1)]
        self.assertEqual(normalize_cuts(cuts), cuts)

    def test_export_validation_remains_strict(self):
        for cuts in ([(2, 1)], [(1, 2), (1.5, 3)], [(-1, 1)], [(1, 7)]):
            with self.subTest(cuts=cuts):
                with self.assertRaisesRegex(ValueError, "Invalid or overlapping video cuts"):
                    retained_segments(6, cuts)


class AiWaitCutsTest(unittest.TestCase):
    def setUp(self):
        self.ctx = CaptureContext("http://benchlens:8081", "", "", "", "en",
                                  page_created_epoch=100)
        self.page = Mock(url=self.ctx.url + "/")

    def wait(self, intervals):
        self.page.wait_for_function.return_value.json_value.return_value = intervals
        self.ctx.wait_ai_buttons(self.page)

    def assertCuts(self, expected):
        self.assertEqual(len(self.ctx.cuts), len(expected))
        for actual, wanted in zip(self.ctx.cuts, expected):
            for a, b in zip(actual, wanted):
                self.assertAlmostEqual(a, b)

    def test_short_missing_interval_gets_cut(self):
        intervals = [(100770, 100800)]  # select-reorder: 0.77–0.80s (30ms).
        self.assertFalse(ai_missing_frames_removed(intervals, 100, self.ctx.cuts))
        self.wait(intervals)
        self.assertCuts([(0.68, 0.92)])
        self.assertTrue(ai_missing_frames_removed(intervals, 100, self.ctx.cuts))
        self.wait(intervals)
        self.assertCuts([(0.68, 0.92)])  # Re-reading adds no duplicate.

    def test_multiple_padded_intervals_merge_even_when_added_earlier(self):
        self.ctx.add_cut(3, 4)
        intervals = [(100900, 100930), (100770, 100800), (101060, 101090)]
        self.wait(intervals)
        self.assertCuts([(0.68, 1.20), (3, 4)])
        self.assertTrue(ai_missing_frames_removed(intervals, 100, self.ctx.cuts))
        retained_segments(5, self.ctx.cuts)

    def test_zero_clamp(self):
        self.wait([(100020, 100050)])
        self.assertCuts([(0, 0.16)])

    def test_no_missing_intervals(self):
        self.wait([])
        self.assertEqual(self.ctx.cuts, [])

    def test_merge_with_omitted_wait_in_both_orders(self):
        self.ctx.video_started = 10
        for ai_first in (True, False):
            with self.subTest(ai_first=ai_first):
                self.ctx.cuts.clear()
                if ai_first:
                    self.wait([(102000, 102030)])
                with patch("helpers.time.monotonic", side_effect=[10.5, 14.5]):
                    with self.ctx.wait_omitted(self.page):
                        pass
                if not ai_first:
                    self.wait([(102000, 102030)])
                self.assertCuts([(1.5, 4.4)])
                self.assertTrue(ai_missing_frames_removed(
                    [(102000, 102030)], 100, self.ctx.cuts))
                retained_segments(5, self.ctx.cuts)


class ClassificationLabelsTest(unittest.TestCase):
    def test_both_languages_enter_the_same_sample_names(self):
        from contextlib import ExitStack
        import photo_scenes
        from strings import STRINGS
        for lang in ('en', 'ja'):
            page, card, ctx = Mock(), Mock(), Mock()
            card.locator.return_value.input_value.return_value = ''
            entered = []
            ctx.type.side_effect = lambda _page, _field, key, index: entered.append(STRINGS[lang][key][index])
            with ExitStack() as stack:
                for name in ('open_experiment', 'select_photos', 'tap', 'ai_action', 'scene', 'save_note'):
                    stack.enter_context(patch.object(photo_scenes, name))
                stack.enter_context(patch.object(photo_scenes, 'panel', return_value=card))
                photo_scenes.compare(page, lang, ctx, 'classify')
                photo_scenes.select_photos.assert_called_once_with(
                    page, ctx, ['P4', 'P5', 'P6'], hold_ms=500)
            self.assertEqual(entered, ['Homo-X', 'Homo-Y'])


if __name__ == '__main__':
    unittest.main()
