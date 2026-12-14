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


if __name__ == '__main__': unittest.main()
