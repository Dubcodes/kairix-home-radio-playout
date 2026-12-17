import json
import os
from pathlib import Path
import re
import tempfile
import unittest

from build_settings import schema
from configuration import normalize


HTML = Path(__file__).with_name('Settings.html')


class EditorTests(unittest.TestCase):
    def test_embedded_schema_matches_python_and_defaults_validate(self):
        match = re.search(r'<script id="schema" type="application/json">(.*?)</script>',
                          HTML.read_text(encoding='utf-8'), re.S)
        self.assertIsNotNone(match)
        embedded = json.loads(match.group(1))
        self.assertEqual(embedded, schema())
        normalize(embedded['defaults'])
        self.assertIn('log_backups', embedded['integer_fields'])
        self.assertNotIn('show_cooldown_seconds', embedded['operational_integer_fields'])
        for port in (0, 65536, 1883.5, True, None):
            with self.subTest(port=port), self.assertRaises(ValueError):
                normalize({'mqtt': {'port': port}})
        with self.assertRaises(ValueError):
            normalize({'mqtt': {'tls': None}})

    def test_browser_import_validate_and_download_round_trip(self):
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            self.skipTest('Playwright unavailable')
        with sync_playwright() as playwright:
            try:
                browser = playwright.chromium.launch(channel=os.environ.get('KAIRIX_BROWSER', 'chrome'), headless=True)
            except Exception as exc:
                self.skipTest('Browser unavailable: ' + str(exc)[:100])
            try:
                page = browser.new_page(accept_downloads=True)
                page.goto(HTML.as_uri())
                self.assertIn('Kairix Radio', page.title())
                page.set_viewport_size({'width': 360, 'height': 720})
                self.assertTrue(page.evaluate('document.body.scrollWidth<=innerWidth'))
                self.assertTrue(page.evaluate("document.getElementById('setting-mqtt.host').closest('.field').hidden"))
                page.evaluate("set('normalization_enabled',true);overview()")
                self.assertIn('Enable audio analysis', page.locator('#overview').inner_text())
                page.evaluate("importDoc({schema_version:1,music_folder:'Old Music',custom:{preserve:42},mqtt:{host:'localhost'}})")
                self.assertEqual(page.evaluate('doc.music_folders'), ['Old Music'])
                self.assertEqual(page.evaluate('doc.custom.preserve'), 42)
                page.locator('#validate').click()
                self.assertIn('valid', page.locator('#notice').inner_text())
                page.evaluate('window.showSaveFilePicker=undefined')
                with page.expect_download() as info:
                    page.locator('#save').click()
                with tempfile.TemporaryDirectory() as root:
                    saved = Path(root)/'config.json'
                    info.value.save_as(saved)
                    result = json.loads(saved.read_text(encoding='utf-8'))
                    self.assertEqual(result['custom'], {'preserve': 42})
                    self.assertEqual(result['mqtt']['host'], 'localhost')
                    normalize(result)
                page.evaluate("importDoc({schema_version:2,music_folders:['Old, Music'],operational_defaults:{enabled:true,music_min:3,music_max:4}})")
                self.assertTrue(page.locator('#setting-auto_start').is_checked())
                self.assertEqual(page.get_by_label('music_per_cycle minimum', exact=True).input_value(), '3')
                page.evaluate("set('auto_start',false)")
                self.assertFalse(page.evaluate("get('enabled')"))
                self.assertEqual(page.evaluate('doc.music_folders'), ['Old, Music'])
                page.evaluate("importDoc({schema_version:2});set('music_per_cycle',[4,1])")
                page.locator('#validate').click()
                self.assertIn('minimum', page.locator('#notice').inner_text())
                page.evaluate("importDoc(JSON.parse('{\"schema_version\":2,\"__proto__\":{\"polluted\":true},\"operational_defaults\":{\"show_cooldown_seconds\":0.5}}'))")
                self.assertFalse(page.evaluate('Object.prototype.polluted===true'))
                self.assertEqual(page.evaluate("document.querySelector('[data-key=show_cooldown_seconds]').step"), 'any')
                page.locator('#validate').click()
                self.assertIn('valid', page.locator('#notice').inner_text())
                page.evaluate("set('log_backups',1.5)")
                page.locator('#validate').click()
                self.assertIn('Invalid log_backups', page.locator('#notice').inner_text())
                page.evaluate("set('log_backups',5);doc.mqtt.port=1883.5")
                page.locator('#validate').click()
                self.assertIn('Invalid mqtt.port', page.locator('#notice').inner_text())
                page.evaluate("doc.mqtt.port=1883;doc.analysis_enabled=null")
                page.locator('#validate').click()
                self.assertIn('Invalid analysis_enabled', page.locator('#notice').inner_text())
            finally:
                browser.close()


if __name__ == '__main__': unittest.main()
