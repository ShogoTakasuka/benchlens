"""Host-only demo regression tests. Run: python3 -B demo/capture/selftest_demo.py"""
from contextlib import redirect_stdout
from io import StringIO
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from helpers import assert_clear_of_fixed, FixedOverlapError
from strings import STRINGS

DEMO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(DEMO))
import capture_env as env


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class MediaInsertionTests(unittest.TestCase):
    def test_public_matrix_and_compare_refresh_preserve_document_position(self):
        import insert_media

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            report = root / "demo/out/capture-report.json"
            report.parent.mkdir(parents=True)
            matrix = root / "matrix"
            rows = []
            snapshots = {}
            for lang in ("en", "ja"):
                docs = root / "docs" / lang
                docs.mkdir(parents=True)
                media = root / "docs/media" / lang
                media.mkdir(parents=True)
                for ident in ("compare", "choose-llm", "manage-users", "accounts"):
                    rows.append({"id": ident, "lang": lang, "status": "ok", "preview": False,
                                 "ai_model": "gemma3:12b" if ident == "compare" else None})
                    for ext in ("gif", "png"):
                        (media / f"{ident}.{ext}").touch()
                for name in ("ai-features.md", "settings.md"):
                    path = docs / name
                    snapshots[path] = (DEMO.parent / "docs" / lang / name).read_text()
                    path.write_text(snapshots[path])
            (root / "README.md").write_text((DEMO.parent / "README.md").read_text())
            expected = "".join(f"{row['id']} {row['lang']}\n" for row in rows)
            rows.append({"id": "crop", "lang": "ja", "status": "ok", "preview": True})
            report.write_text(json.dumps(rows))
            matrix.write_text(expected + "crop ja\n")
            with patch.object(insert_media, "__file__", root / "demo/capture/insert_media.py"):
                with patch.object(sys, "argv", ["insert_media.py", "--public-matrix", str(matrix)]):
                    self.assertEqual(insert_media.main(), 0)
            self.assertEqual(matrix.read_text(), expected)
            for path, original in snapshots.items():
                self.assertEqual(path.read_text(), original)

            for lang in ("en", "ja"):
                features = root / "docs" / lang / "ai-features.md"
                # Force an alt-text update, as happens on a refresh.
                old = features.read_text().replace("(gemma3:12b)](../media/" + lang + "/compare",
                                                   "(old-model)](../media/" + lang + "/compare")
                features.write_text(old)
                insert_media.insert(root, "compare", lang)
                self.assertEqual(features.read_text(), snapshots[features])

                settings = root / "docs" / lang / "settings.md"
                for ident in ("accounts", "choose-llm", "manage-users"):
                    insert_media.insert(root, ident, lang)
                    text = settings.read_text()
                    destination = insert_media.DESTINATIONS[ident][1 if lang == "en" else 2]
                    section = text.split(f"\n## {destination}\n", 1)[1].split("\n## ", 1)[0]
                    for ext in ("gif", "png"):
                        link = f"../media/{lang}/{ident}.{ext}"
                        self.assertIn(link, section)
                        self.assertEqual(text.count(link + ")"), 1)


class AccountSetupTests(unittest.TestCase):
    def test_admin_registers_first_and_approves_ordinary_user(self):
        from helpers import CaptureContext, setup_accounts

        ctx = CaptureContext("http://benchlens:8081", "", "demo-password-fixture", "", "en")
        api = Mock()
        with patch("helpers.demo_api", side_effect=[
            {"status": "active"}, {"role": "admin", "status": "active"}, {"status": "pending"},
            {"users": [{"id": 2, "username": "demo", "role": "user", "status": "pending"}]},
            {"role": "user", "status": "active"},
        ]) as request:
            setup_accounts(api, ctx, ctx.url, ordinary_status="active")
        args = [call.args[3:] for call in request.call_args_list]
        self.assertEqual([arg[0] for arg in args], ["/api/auth/register", "/api/auth/login",
                         "/api/auth/register", "/api/admin/users", "/api/admin/users/2/approve"])
        self.assertEqual([arg[1]["username"] for arg in args[:3]], ["demo-admin", "demo-admin", "demo"])

    def test_error_reports_detail_code_without_message(self):
        from helpers import DemoApiError, demo_api

        api = Mock()
        api.post.return_value = Mock(ok=False, status=400)
        api.post.return_value.json.return_value = {"detail": {"code": "duplicate_user", "message": "private"}}
        with self.assertRaisesRegex(DemoApiError, r"^Demo setup POST /api/auth/register: HTTP 400 \(duplicate_user\)$"):
            demo_api(api, "post", "http://benchlens:8081", "/api/auth/register")


class EnvironmentTests(unittest.TestCase):
    def test_actual_container_image_tag_or_unknown(self):
        with patch.object(env.subprocess, 'check_output') as inspect:
            for image, expected in [('elabftw/elabimg:6.1.0', '6.1.0'),
                                    ('docker.io/elabftw/elabimg:6.0.9', '6.0.9'),
                                    ('elabftw/elabimg:latest', '不明'),
                                    ('elabftw/elabimg@sha256:abc', '不明'),
                                    ('elabftw/elabimg', '不明')]:
                inspect.return_value = image + '\nbenchlens-demo\nelabftw-demo\n'
                self.assertEqual(env.elab_version('a' * 64), expected)
            inspect.return_value = 'elabftw/elabimg:6.1.0\nproduction\nelabftw-demo'
            self.assertEqual(env.elab_version('a' * 64), '不明')
            inspect.side_effect = subprocess.CalledProcessError(1, 'docker')
            self.assertEqual(env.elab_version('a' * 64), '不明')
            inspect.reset_mock()
            for invalid in ('', 'elabftw', 'a' * 64 + '\n' + 'b' * 64):
                self.assertEqual(env.elab_version(invalid), '不明')
            inspect.assert_not_called()

    def test_legacy_compare_publish_and_manifest_readers(self):
        with tempfile.TemporaryDirectory(dir=DEMO / 'capture') as folder:
            root = Path(folder)
            current, baseline = root / 'current.json', root / 'capture-env.json'
            legacy = {k: 'fixture' for k in env.FIELDS if k != 'elabftw'}
            current.write_text(json.dumps(legacy))
            baseline.write_text(json.dumps(dict(legacy, changed_at='old')))
            self.assertEqual(env.read_current(current)['elabftw'], '不明')
            media = root / 'MEDIA.md'
            original = (DEMO.parent / 'docs/media/MEDIA.md').read_text()
            media.write_text(original)
            matrix = root / 'matrix'
            matrix.write_text('experiments en\n')

            def cli(*args):
                with patch.object(sys, 'argv', ['capture_env.py', *map(str, args)]), redirect_stdout(StringIO()):
                    return env.main()

            # An old baseline remains unchanged until successful publication.
            with patch.object(env, 'elab_version', return_value='6.1.0'):
                self.assertEqual(cli('compare', current, baseline, '--elab-container', 'a' * 64), 1)
            self.assertNotIn('elabftw', json.loads(baseline.read_text()))
            self.assertEqual(json.loads(current.read_text())['elabftw'], '6.1.0')
            self.assertEqual(cli('publish', current, baseline, '--matrix', matrix, '--allow-env-change'), 0)
            self.assertEqual(json.loads(baseline.read_text())['elabftw'], '6.1.0')
            published = media.read_text()
            block = published.split(env.START)[1].split(env.END)[0]
            self.assertIn('| elabftw | 6.1.0 |', block)
            self.assertIn('対象外の id・言語は古い環境のまま', block)

            def rows(text):
                return [line for line in text.splitlines() if len(line.strip('|').split('|')) == 9]

            self.assertEqual(rows(original), rows(published))
            # Exercise stale-ids' actual parser with the generated environment block.
            stale = load('stale_ids_test', DEMO / 'stale-ids.py')
            (root / 'docs/media').mkdir(parents=True)
            (root / 'docs/media/MEDIA.md').write_text(published)
            with patch.object(stale, 'ROOT', root), patch.object(stale, 'app_tree', return_value='a' * 40), \
                    patch.object(stale, 'git', return_value=b'a' * 40), redirect_stdout(StringIO()):
                self.assertEqual(stale.main(), 0)
            # A second compare accepts the enriched JSON and matches the baseline.
            self.assertEqual(cli('compare', current, baseline), 0)


class CaptureTests(unittest.TestCase):
    def test_experiments_category_scenes_and_badges(self):
        script = load('experiments_test', DEMO / 'capture/scripts/experiments.py')
        for lang in ('en', 'ja'):
            with self.subTest(lang=lang):
                page, ctx, listing, selects = Mock(), Mock(), Mock(), Mock()
                options = [Mock() for _ in range(4)]
                selects.nth.side_effect = lambda index: options[index]
                page.locator.side_effect = lambda selector: listing if selector == '.experiment-list' else selects
                selected = ['all', '', '']
                visible = {1, 2, 3, 4}
                scenes, categories = [], STRINGS[lang]['categories']
                badges = {n: categories[0 if n in (1, 3) else 1] for n in visible}

                def choose(_page, locator, *, value=None, label=None):
                    selected[options.index(locator)] = label if label is not None else value

                def tap(_page, locator):
                    nonlocal visible
                    visible = {n for n in range(1, 5)
                               if (selected[0] == 'all' or n <= 2)
                               and (not selected[1] or n in (2, 4))
                               and (not selected[2] or badges[n] == selected[2])}

                def title_locator(title, **_kwargs):
                    n = STRINGS[lang]['experiments'].index(title) + 1
                    title_node, card = Mock(), Mock()

                    def wait(*, state):
                        self.assertEqual(state == 'visible', n in visible)

                    title_node.wait_for.side_effect = wait
                    title_node.locator.return_value = card

                    def badge_locator(name, **_kwargs):
                        badge = Mock()
                        badge.wait_for.side_effect = lambda **_: self.assertEqual(name, badges[n])
                        return badge

                    card.get_by_text.side_effect = badge_locator
                    card.locator.return_value.last.inner_text.side_effect = lambda: badges[n]
                    return title_node

                listing.get_by_text.side_effect = title_locator
                for node in (listing, *options):
                    node.bounding_box.return_value = dict(y=100, height=200)
                with patch.object(script, 'choose', side_effect=choose), \
                        patch.object(script, 'tap', side_effect=tap), \
                        patch.object(script, 'scroll_scene'), \
                        patch.object(script, 'assert_clear_of_fixed', side_effect=lambda _: scenes.append(set(visible))):
                    script.run(page, lang, ctx)
                self.assertEqual(scenes, [{1, 2, 3, 4}, {1, 2}, {1, 2, 3, 4}, {2, 4},
                                          {1, 2, 3, 4}, {1, 3}, {2, 4}])
                ctx.shot.assert_called_once_with(page)
                # A numeric badge must fail even when filtering is otherwise correct.
                badges[1] = '101'
                selected[:] = ['all', '', '']
                visible = {1, 2, 3, 4}
                with patch.object(script, 'scroll_scene'), self.assertRaises(AssertionError):
                    script.run(page, lang, ctx)

    def test_back_heading_logout_overlap_js(self):
        # Execute the real DOM checker in Node with geometry fixtures, as selftest_elab does.
        fixture = r"""
        global.innerWidth=390; global.innerHeight=844; global.Node={TEXT_NODE:3};
        const rect=y=>({left:200,right:380,top:y,bottom:y+30});
        const node=(text,tag,y)=>({textContent:text,childNodes:[{nodeType:3,textContent:text}],
          parentElement:null,clientLeft:0,clientTop:0,clientWidth:180,clientHeight:30,
          matches:s=>s.split(',').includes(tag), getBoundingClientRect:()=>rect(y)});
        const cluster=node('', 'div', 0);
        cluster.contains=()=>false;
        cluster.querySelectorAll=()=>[{textContent:'EN'},{textContent:'日本語'}];
        global.getComputedStyle=e=>({position:e===cluster?'fixed':'static',display:'block',
          visibility:'visible',opacity:'1',overflowX:'visible',overflowY:'visible'});
        let candidate;
        global.document={querySelectorAll:s=>s==='.app-container > div'?[cluster]:
          s==='body *'?[candidate]:[],
          createRange:()=>({selectNodeContents:()=>{},getClientRects:()=>[candidate.getBoundingClientRect()]})};
        """

        def evaluate(script):
            program = fixture + 'const check=(' + script + '); const results=[];'
            program += "for(const label of ['Back','戻る','New Profile','新しいプロファイルを追加','Logout','ログアウト']) {"
            program += "for(const y of [0,60]) {candidate=node(label,label.includes('Profile')||label.includes('プロファイル')?'h2':'button',y); results.push(check());}}"
            program += 'console.log(JSON.stringify(results));'
            result = subprocess.run(['node', '-e', program], check=True, capture_output=True, text=True)
            results = json.loads(result.stdout)
            for index, result in enumerate(results):
                self.assertEqual(bool(result['overlaps']), index % 2 == 0)
            return results[0]

        page = Mock(url='http://benchlens:8081')
        page.evaluate.side_effect = evaluate
        with self.assertRaisesRegex(FixedOverlapError, 'Back'):
            assert_clear_of_fixed(page)

    def test_connect_checks_vault_and_new_profile(self):
        script = load('connect_test', DEMO / 'capture/scripts/connect.py')
        for lang in ('en', 'ja'):
            page, ctx = Mock(), Mock()
            page.locator.return_value.locator.return_value.nth.return_value.input_value.return_value = ctx.elab_url
            with patch.object(script, 'tap'), patch.object(script, 'assert_clear_of_fixed') as check:
                script.run(page, lang, ctx)
                self.assertEqual(check.call_count, 2)


if __name__ == '__main__':
    unittest.main()
