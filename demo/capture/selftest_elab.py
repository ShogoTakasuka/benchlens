"""Host-only crop, font and layout policy tests; no Playwright/Docker.

Run: python3 -B demo/capture/selftest_elab.py
"""
import json
import subprocess
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, Mock

from elab import (FE, ELAB_NOTICE, FONT_START, FONT_END, ElabCaptureError,
                  allowed_font, check_font_families, is_elab_url, verify_elab_fonts,
                  color_near, cropped_height, footer_crop_bottom, logo_in_retained_area, inspect_elab,
                  install_elab_observer, login_cookies, check_top_band)
from unittest.mock import patch
from run import manifest, SAMPLE_NOTE


class ElabTests(unittest.TestCase):
    def test_allowed_fonts(self):
        families = ['Noto Sans', 'Noto Sans CJK JP', 'Noto Color Emoji',
                    'Lato', 'Font Awesome 6 Free', 'Font Awesome 6 Brands']
        for name in families:
            self.assertTrue(allowed_font(name), name)
        self.assertEqual(check_font_families(families + ['Lato']), sorted(families))
        for name in ['Material Icons', 'Arial', 'Helvetica', 'Font Awesome 5 Free', 'Lato Extra']:
            self.assertFalse(allowed_font(name), name)
            with self.assertRaisesRegex(ElabCaptureError, name):
                check_font_families(['Noto Sans', name])
        with self.assertRaises(ElabCaptureError):
            check_font_families([])

    def test_https_origin_boundary(self):
        for path in ('/', '/ucp.php?tab=4'):
            self.assertTrue(is_elab_url(FE + path))
        for origin in ('http://elabftw-demo:8080', FE + '.example.org',
                       'https://elabftw-demo:8081', FE + '@other.example.org'):
            self.assertFalse(is_elab_url(origin))
        from helpers import demo_origin
        self.assertEqual(demo_origin(FE, 'elabftw-demo:8080'), FE)
        with self.assertRaises(ValueError):
            demo_origin('http://elabftw-demo:8080', 'elabftw-demo:8080')

    def test_crop_dimensions(self):
        self.assertEqual(cropped_height(0), 844)
        self.assertEqual(cropped_height(40), 804)
        self.assertEqual(cropped_height(41, 2), 1606)
        for value in (-1, 844, 40.5, True):
            with self.assertRaises(ValueError):
                cropped_height(value)

    def test_footer_crop_and_overlap(self):
        footer = dict(visible=True, top=800.7, bottom=870, left=0, right=390)
        self.assertEqual(footer_crop_bottom([footer]), 44)
        self.assertEqual(footer_crop_bottom([dict(footer, top=844)]), 0)
        self.assertEqual(footer_crop_bottom([dict(footer, visible=False)]), 0)
        self.assertEqual(footer_crop_bottom([dict(footer, left=390)]), 0)
        self.assertEqual(footer_crop_bottom([dict(footer, top=-5, bottom=0)]), 0)
        self.assertEqual(footer_crop_bottom([]), 0)
        self.assertEqual(footer_crop_bottom([footer, dict(footer, top=790)]), 54)
        self.assertEqual(footer_crop_bottom([dict(footer, top=-5)]), 844)
        self.assertEqual(cropped_height(40, crop_bottom=44), 760)
        self.assertEqual(cropped_height(40, 2, 44), 1520)
        for value in (-1, 804, 844, True, 2.5):
            with self.assertRaises(ValueError):
                cropped_height(40, crop_bottom=value)
        self.assertFalse(logo_in_retained_area(dict(footer, top=800), 40, 44))
        self.assertTrue(logo_in_retained_area(dict(footer, top=799.9), 40, 44))
        page = Mock()
        page.evaluate.return_value = dict(bottom=40, color='rgb(52, 58, 64)',
            footers=[footer], logos=[dict(footer, selector='.fa-brands')])
        inspect_elab(page)  # Footer and the icon are both outside the retained area.
        page.evaluate.return_value['logos'][0]['top'] = 799
        with self.assertRaises(ElabCaptureError):
            inspect_elab(page)

    def test_color_distance(self):
        self.assertTrue(color_near((52, 58, 64), (52, 58, 64)))
        self.assertTrue(color_near((55, 61, 67), (52, 58, 64)))
        self.assertFalse(color_near((255, 255, 255), (52, 58, 64)))
        self.assertTrue(color_near((45, 0, 0), (0, 0, 0)))
        self.assertFalse(color_near((46, 0, 0), (0, 0, 0)))

    def test_logo_in_retained_region(self):
        logo = dict(visible=True, top=2, bottom=38, left=10, right=100)
        self.assertFalse(logo_in_retained_area(logo, 40))
        self.assertFalse(logo_in_retained_area(dict(logo, bottom=40), 40))
        self.assertTrue(logo_in_retained_area(dict(logo, bottom=41), 40))
        self.assertTrue(logo_in_retained_area(dict(logo, top=60, bottom=90), 40))
        self.assertFalse(logo_in_retained_area(dict(logo, visible=False, bottom=90), 40))
        self.assertFalse(logo_in_retained_area(dict(logo, left=400, right=500, bottom=90), 40))
        self.assertFalse(logo_in_retained_area(dict(logo, top=850, bottom=900), 40))
        page = Mock()
        page.evaluate.return_value = dict(bottom=40, color='rgb(52, 58, 64)',
                                         logos=[dict(logo, bottom=41, selector='img.logo-header')])
        with self.assertRaisesRegex(ElabCaptureError, 'img.logo-header'):
            inspect_elab(page)

    def test_actual_js_logo_selection(self):
        from elab import LAYOUT_SCRIPT
        fixture = r"""
        const images = [
          {src:'/assets/brand.svg', className:''},
          {src:'/assets/plain.png', className:'LOGO small'},
          {src:'/app/download.php?f=sample.jpg', className:'body-image'}
        ].map((attrs, i) => ({...attrs, tagName:'IMG', id:'', parentElement:null,
          closest:() => null,
          matches:() => false, getAttribute:k => k === 'class' ? attrs.className : attrs[k],
          getBoundingClientRect:() => ({top:60,bottom:90,left:0,right:30,width:30,height:30}),
          getClientRects:() => [1]}));
        const nav = {getBoundingClientRect:() => ({bottom:40.1})};
        global.document = {images,
          querySelector:() => nav, querySelectorAll:s => s === '*' ? images : []};
        global.getComputedStyle = () => ({display:'block',visibility:'visible',opacity:'1',
          backgroundColor:'rgb(52, 58, 64)'});
        """
        result = subprocess.run(['node', '-e', fixture +
            'console.log(JSON.stringify((' + LAYOUT_SCRIPT + ')()));'],
            check=True, capture_output=True, text=True)
        layout = json.loads(result.stdout)
        self.assertEqual(layout['bottom'], 41)
        self.assertEqual(len(layout['logos']), 2)
        self.assertEqual(layout['logos'][0]['selector'], 'IMG')
        self.assertEqual(layout['logos'][1]['selector'], 'IMG.LOGO small')

    def test_actual_js_footer_brands_svg_and_alt(self):
        from elab import LAYOUT_SCRIPT
        fixture = r"""
        const el = (tagName, attrs={}, top=810) => ({tagName, id:'', children:[],
          parentElement:null, textContent:'',
          getAttribute:k=>attrs[k] || '', closest:()=>null,
          querySelector:()=>null, querySelectorAll:()=>[],
          getBoundingClientRect:()=>({top,bottom:top+25,left:0,right:390,width:390,height:25}),
          getClientRects:()=>[1]});
        const icon=el('I', {class:'fa-brands fa-github'});
        const font=el('I', {}, 815); font.font='Font Awesome 6 Brands';
        const image=el('IMG', {alt:'Vendor logo'}, 70);
        const svg=el('svg', {'aria-label':'GitHub logo'}, 80); svg.closest=()=>svg;
        const footer=el('FOOTER', {}, 800.5);
        const solid=el('I', {class:'fa-solid'}, 799.2);
        footer.querySelectorAll=()=>[icon,solid];
        const credit=el('SPAN'); credit.textContent='Powered by eLabFTW';
        const block=el('DIV', {}, 801); block.textContent=credit.textContent;
        block.children=[credit,icon]; credit.parentElement=block;
        block.querySelector=()=>icon; block.querySelectorAll=()=>[icon,solid];
        global.getComputedStyle=e=>({display:'block',visibility:'visible',opacity:'1',
          backgroundColor:'rgb(52, 58, 64)',fontFamily:e.font || 'Lato'});
        const nav={getBoundingClientRect:()=>({bottom:40})};
        let withFooter=true;
        global.document={body:{}, querySelector:()=>nav,
          querySelectorAll:s=>s==='footer' ? (withFooter ? [footer] : []) :
            s==='body *' ? [block,credit,icon] : [icon,font,image,svg]};
        """
        script = fixture + 'const inspect=(' + LAYOUT_SCRIPT + ');' + r"""
        const a=inspect(); withFooter=false; const b=inspect();
        console.log(JSON.stringify([a,b]));
        """
        result = subprocess.run(['node', '-e', script], check=True, capture_output=True, text=True)
        direct, fallback = json.loads(result.stdout)
        self.assertEqual(len(direct['logos']), 4)
        self.assertEqual(footer_crop_bottom(direct['footers']), 45)
        self.assertEqual(footer_crop_bottom(fallback['footers']), 45)
        self.assertEqual(direct['footers'][0]['selector'], 'FOOTER')
        self.assertEqual(fallback['footers'][0]['selector'], 'DIV')

    def test_layout_observer_records_max_and_logo(self):
        from helpers import CaptureContext
        ctx = CaptureContext('http://benchlens:8081', FE, 'unused', 'unused', 'en')
        context = Mock()
        install_elab_observer(context, ctx)
        ctx.elab_observing = True
        record = context.expose_binding.call_args.args[1]
        for h, top in ((40, 820), (42, 799.5), (0, 810)):
            record(None, dict(bottom=h, color='rgb(52, 58, 64)', logos=[], footers=[
                dict(visible=True, top=top, bottom=880, left=0, right=390)]))
        self.assertEqual(ctx.elab_crop_bottom, 45)
        self.assertEqual(len(ctx.elab_footer_measurements), 3)
        self.assertEqual(ctx.elab_crop_top, 42)
        self.assertEqual(ctx.elab_nav_colors, [(52, 58, 64)])
        record(None, dict(bottom=40, color='rgb(52, 58, 64)', logos=[
            dict(selector='img.brand', visible=True, top=60, bottom=90, left=0, right=30)]))
        self.assertIn('img.brand', ctx.elab_layout_errors[0])
        context.route.assert_not_called()
        self.assertNotIn('createElement', context.add_init_script.call_args.args[0])

    def test_login_uses_direct_https_without_route(self):
        browser = MagicMock()
        context = browser.new_context.return_value
        login_cookies(browser, 'test-only')
        self.assertTrue(browser.new_context.call_args.kwargs['ignore_https_errors'])
        context.route.assert_not_called()
        context.cookies.assert_called_once_with(FE)
        context.close.assert_called_once()

    def test_top_band_raw_samples(self):
        with patch('elab.subprocess.run') as run:
            run.return_value.stdout = bytes([255, 255, 255, 250, 250, 250])
            self.assertEqual(check_top_band(Path('fixture.mp4'), [(52,58,64)], video=True), 2)
            self.assertIn('fps=2,crop=iw:6:0:0:exact=1,scale=1:1:flags=area,format=rgb24',
                          run.call_args.args[0])
            run.return_value.stdout = bytes([52,58,64])
            with self.assertRaises(ElabCaptureError):
                check_top_band(Path('fixture.png'), [(52,58,64)])

    def test_cdp_checks_every_element(self):
        page = Mock()
        session = page.context.new_cdp_session.return_value
        seen = []

        def send(method, params=None):
            if method == 'DOM.getDocument':
                return {'root': {'nodeId': 1}}
            if method == 'DOM.querySelectorAll':
                self.assertEqual(params, {'nodeId': 1, 'selector': '*'})
                return {'nodeIds': [2, 3, 4]}
            if method == 'CSS.getPlatformFontsForNode':
                seen.append(params['nodeId'])
                return {'fonts': [{'familyName': 'Lato' if params['nodeId'] == 3 else 'Noto Sans',
                                   'glyphCount': 5}]}
            return {}
        session.send.side_effect = send
        self.assertEqual(verify_elab_fonts(page), ['Lato', 'Noto Sans'])
        self.assertEqual(set(seen), {2, 3, 4})
        session.detach.assert_called_once()

    def test_cdp_font_snapshot_retries(self):
        missing = 'CSS.getPlatformFontsForNode: Could not find node with given id'
        for errors, attempts, succeeds in [
            ([missing], 2, True),
            ([missing] * 3, 3, False),
            (['CDP session closed'], 1, False),
        ]:
            with self.subTest(errors=errors):
                page = Mock()
                session = page.context.new_cdp_session.return_value
                snapshots = []

                def send(method, params=None):
                    if method == 'DOM.getDocument':
                        snapshots.append([])
                        return {'root': {'nodeId': len(snapshots) * 10}}
                    if method == 'DOM.querySelectorAll':
                        root_id = params['nodeId']
                        return {'nodeIds': [root_id + 1, root_id + 2]}
                    if method == 'CSS.getPlatformFontsForNode':
                        seen = snapshots[-1]
                        seen.append(params['nodeId'])
                        if len(snapshots) <= len(errors) and len(seen) == 2:
                            raise RuntimeError(errors[len(snapshots) - 1])
                        family = 'Lato' if len(snapshots) == 1 else 'Noto Sans'
                        return {'fonts': [{'familyName': family, 'glyphCount': 1}]}
                    return {}

                session.send.side_effect = send
                if succeeds:
                    self.assertEqual(verify_elab_fonts(page), ['Noto Sans'])
                else:
                    with self.assertRaises(RuntimeError) as caught:
                        verify_elab_fonts(page)
                    self.assertEqual(str(caught.exception), errors[-1])
                self.assertEqual(len(snapshots), attempts)
                for index, seen in enumerate(snapshots, start=1):
                    self.assertCountEqual(seen, [index * 10 + 1, index * 10 + 2])
                self.assertEqual(session.detach.call_count, attempts)

    def test_cdp_brands_position_and_pseudo_elements(self):
        page = Mock()
        session = page.context.new_cdp_session.return_value
        rect = dict(visible=True, top=810, bottom=830, left=0, right=20)
        def send(method, params=None):
            if method == 'DOM.getDocument':
                return {'root': {'nodeId': 1, 'children': [
                    {'nodeId': 2, 'nodeType': 1, 'pseudoElements': [
                        {'nodeId': 3, 'nodeType': 1, 'pseudoType': 'before'}]}]}}
            if method == 'DOM.querySelectorAll':
                return {'nodeIds': [2]}
            if method == 'CSS.getPlatformFontsForNode':
                return {'fonts': [{'familyName': 'Font Awesome 6 Brands Regular'
                    if params['nodeId'] == 3 else 'Lato', 'glyphCount': 1}]}
            if method == 'DOM.resolveNode':
                self.assertEqual(params['nodeId'], 2)
                return {'object': {'objectId': 'icon'}}
            if method == 'Runtime.callFunctionOn':
                return {'result': {'value': rect}}
            return {}
        session.send.side_effect = send
        self.assertIn('Font Awesome 6 Brands Regular', verify_elab_fonts(page, 40, 44))
        rect['top'] = 799
        with self.assertRaisesRegex(ElabCaptureError, 'Font Awesome 6 Brands'):
            verify_elab_fonts(page, 40, 44)
        rect['visible'] = False
        verify_elab_fonts(page, 40, 44)

    def test_api_key_insertion_preserves_prose_and_readme(self):
        from insert_media import insert, DESTINATIONS, README_FEATURES
        from ids import PHOTO_IDS, AI_IDS
        self.assertIn('api-key', DESTINATIONS)
        for group in (README_FEATURES, PHOTO_IDS, AI_IDS):
            self.assertNotIn('api-key', group)
        fixtures = {
            'en': ('Get an API key in eLabFTW', 'Copy and protect your API key.',
                   'Create a BenchLens account', 'Create your own account.'),
            'ja': ('eLabFTW で API キーを取得する', 'API キーをコピーして保護します。',
                   'BenchLens のアカウントを作成する', '自分のアカウントを作成します。'),
        }
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1] / 'out') as directory:
            root = Path(directory)
            (root / 'demo/out').mkdir(parents=True)
            readme = 'README must stay unchanged\n'
            (root / 'README.md').write_text(readme)
            report = [dict(id='api-key', lang=lang, status='ok', preview=False, photos=[])
                      for lang in ('en', 'ja')]
            (root / 'demo/out/capture-report.json').write_text(json.dumps(report))
            for lang in ('en', 'ja'):
                docs = root / 'docs' / lang
                docs.mkdir(parents=True)
                media = root / 'docs/media' / lang
                media.mkdir(parents=True)
                for suffix in ('gif', 'png'):
                    (media / f'api-key.{suffix}').write_bytes(b'test fixture')
                section, prose, next_section, next_prose = fixtures[lang]
                before = (f'# BenchLens\n\n## {section}\n\n{prose}\n\n'
                          f'## {next_section}\n\n{next_prose}\n')
                path = docs / 'getting-started.md'
                path.write_text(before)
                insert(root, 'api-key', lang)
                once = path.read_text()
                insert(root, 'api-key', lang)
                self.assertEqual(path.read_text(), once)
                added = [line for line in once.splitlines() if f'../media/{lang}/api-key.' in line]
                self.assertEqual(len(added), 2)
                # Only the image block is added, before the following section.
                marker = f'\n## {next_section}\n'
                self.assertEqual(once, before.replace(marker, '\n' + '\n'.join(added) + '\n' + marker))
                self.assertEqual((root / 'README.md').read_text(), readme)
            self.assertEqual((root / 'README.md').read_text(), readme)

    def test_upload_extra_still_insertion_and_manifest(self):
        from insert_media import insert
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1] / 'out') as directory:
            root = Path(directory)
            (root / 'demo/out').mkdir(parents=True)
            (root / 'README.md').write_text('- **Image capture and upload**: prose.\n')
            rows = []
            for lang, section, alt in (
                    ('en', 'Upload', 'eLabFTW screen: the uploaded images in the note body'),
                    ('ja', 'アップロード', 'eLabFTW の画面: ノートの本文に入ったアップロード画像')):
                docs = root / 'docs' / lang
                docs.mkdir(parents=True)
                path = docs / 'capture-upload.md'
                path.write_text(f'# Capture\n\n## {section}\n\nOriginal prose.\n')
                media = root / 'docs/media' / lang
                media.mkdir(parents=True)
                files = ['upload.gif', 'upload.png', 'upload-elabftw.png']
                for name in files:
                    (media / name).write_bytes(b'fixture')
                row = dict(id='upload', lang=lang, status='ok', preview=False, photos=[],
                           files=files, feature='Upload', captured_at='test', app_version='test',
                           elab_screens=True, elab_font_families=['Lato'])
                rows.append(row)
                (root / 'demo/out/capture-report.json').write_text(json.dumps(rows))
                insert(root, 'upload', lang)
                once = path.read_text()
                insert(root, 'upload', lang)
                self.assertEqual(path.read_text(), once)
                self.assertIn(f'![{alt}](../media/{lang}/upload-elabftw.png)', once)
                self.assertLess(once.index('/upload.png)'), once.index('/upload-elabftw.png)'))
                self.assertNotIn('upload-elabftw', (root / 'README.md').read_text())
            manifest(root / 'docs/media', root / 'demo/out')
            for lang in ('en', 'ja'):
                line = next(line for line in (root / 'docs/media/MEDIA.md').read_text().splitlines()
                            if line.startswith(f'| upload-elabftw | {lang} |'))
                self.assertIn('upload-elabftw.png', line)
                self.assertNotIn('.gif', line)

    def test_manifest_preserves_evidence_and_environment(self):
        # Keep all temporary output inside demo/out, never touch actual reports.
        out_dir = Path(__file__).resolve().parents[1] / 'out'
        out_dir.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=out_dir) as directory:
            root = Path(directory)
            row = dict(id='api-key', lang='en', status='ok', preview=False,
                       photos=[], feature='API key', captured_at='test', app_version='test',
                       elab_screens=True, elab_font_families=['Lato', 'Noto Sans'])
            (root / 'capture-report.json').write_text(json.dumps([row]))
            manifest(root, root)
            p = root / 'MEDIA.md'
            p.write_text(p.read_text() + '\n<!-- capture-environment -->\nkeep\n<!-- /capture-environment -->\n')
            row.update(id='connect', feature='Connect', elab_screens=False)
            (root / 'capture-report.json').write_text(json.dumps([row]))
            manifest(root, root, updated={('connect', 'en')})
            manifest(root, root, updated={('connect', 'en')})
            text = p.read_text()
            self.assertEqual(text.count(ELAB_NOTICE), 1)
            self.assertEqual(text.count(SAMPLE_NOTE), 1)
            self.assertEqual(text.count(FONT_START), 1)
            self.assertEqual(text.count(FONT_END), 1)
            self.assertIn('- api-key/en: Lato, Noto Sans', text)
            self.assertIn('| api-key | en |', text)
            self.assertIn('<!-- capture-environment -->\nkeep', text)


if __name__ == '__main__':
    unittest.main()
