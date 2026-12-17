import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile

from package import FILES, NAME, build


class PackageTests(unittest.TestCase):
    def test_explicit_source_only_archive_extracts_and_checks(self):
        with tempfile.TemporaryDirectory() as root:
            archive = build(Path(root)/'candidate.zip')
            with zipfile.ZipFile(archive) as bundle:
                names = set(bundle.namelist())
                self.assertEqual(names, {f'{NAME}/{relative}' for relative in FILES})
                self.assertFalse(any('/Data/' in name or name.endswith('.mp3')
                                     or name.endswith('config.json') for name in names))
                bundle.extractall(root)
            extracted = Path(root)/NAME
            self.assertTrue((extracted/'Settings.html').is_file())
            config = extracted/'config.json'
            config.write_bytes((extracted/'config.example.json').read_bytes())
            result = subprocess.run([sys.executable, 'radio.py', '--check'],
                                    cwd=extracted, capture_output=True, text=True,
                                    timeout=20)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn('xSchedule disabled', result.stdout)
            self.assertEqual(json.loads(config.read_text())['schema_version'], 2)
            self.assertFalse((extracted/'Music').exists())

    def test_extracted_normal_and_watchdog_start_restore_live_settings(self):
        with tempfile.TemporaryDirectory() as root:
            with zipfile.ZipFile(build(Path(root)/'candidate.zip')) as bundle:
                bundle.extractall(root)
            extracted = Path(root)/NAME
            (extracted/'config.json').write_bytes((extracted/'config.example.json').read_bytes())
            data = extracted/'Data'
            data.mkdir()
            (data/'settings.json').write_text(json.dumps({
                'schema_version': 1, 'overrides': {'volume': 37, 'enabled': False}}))
            command = """
import radio
from unittest.mock import patch
def check(c):
    assert c.volume == 37 and not c.enabled
    print('loaded saved settings')
    raise KeyboardInterrupt
with patch('radio.Audio'), patch('radio.console'), patch('radio.disable_quickedit'), patch('radio.Controller.tick', check):
    radio.main()
"""
            for flags in ([], ['--recover']):
                result = subprocess.run([sys.executable, '-c', command, *flags],
                                        cwd=extracted, capture_output=True, text=True, timeout=20)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn('loaded saved settings', result.stdout)

    def test_extracted_legacy_migration_backs_up_and_creates_defaults(self):
        with tempfile.TemporaryDirectory() as root:
            archive = build(Path(root)/'candidate.zip')
            with zipfile.ZipFile(archive) as bundle: bundle.extractall(root)
            extracted = Path(root)/NAME
            config = extracted/'config.json'
            legacy = {'music_folder': 'My Music', 'advert_folder': 'Advertisements',
                      'xschedule': {'enabled': False}, 'mqtt': {'enabled': False},
                      'private_future_setting': {'keep': True}}
            original = json.dumps(legacy, indent=2).encode('utf-8')
            config.write_bytes(original)
            command = ('from configuration import load_config; '
                       'load_config("config.json", migrate=True, create_folders=True)')
            result = subprocess.run([sys.executable, '-c', command], cwd=extracted,
                                    capture_output=True, text=True, timeout=20)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            migrated = json.loads(config.read_text(encoding='utf-8'))
            self.assertEqual(migrated['music_folders'], ['My Music'])
            self.assertEqual(migrated['private_future_setting'], {'keep': True})
            self.assertEqual((extracted/'config.json.bak.1').read_bytes(), original)
            for folder in ('Music', 'Advertisements', 'Specials', 'Required Playouts'):
                self.assertTrue((extracted/folder).is_dir())


if __name__ == '__main__': unittest.main()
