"""Execute copied Windows launchers against a stub engine, never the real radio."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
import venv


@unittest.skipUnless(os.name == 'nt', 'Windows batch launchers')
class LauncherTests(unittest.TestCase):
    def test_setup_falls_back_when_py_has_no_registered_python(self):
        source = Path(__file__).resolve().parent
        with tempfile.TemporaryDirectory(prefix='kairix setup ') as directory:
            root = Path(directory).resolve()
            for name in ('setup.bat', 'config.example.json'):
                shutil.copy2(source/name, root/name)
            (root/'py.cmd').write_text('@exit /b 1\n')
            (root/'pip.py').write_text('import sys\nassert sys.argv[1:] == ["install", "-r", "requirements.txt"]\n')
            result = subprocess.run(['cmd.exe', '/d', '/c', 'setup.bat'], cwd=root,
                                    input='', text=True, capture_output=True, timeout=60)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertTrue((root/'.venv/Scripts/python.exe').is_file())
            self.assertEqual((root/'config.json').read_bytes(), (root/'config.example.json').read_bytes())

    def test_setup_preserves_config_and_launchers_forward_modes_and_recovery(self):
        source = Path(__file__).resolve().parent
        with tempfile.TemporaryDirectory(prefix='kairix launchers ') as directory:
            root = Path(directory).resolve()
            venv.EnvBuilder(with_pip=False).create(root / '.venv')
            for name in ('setup.bat', 'check.bat', 'simulate.bat', 'start.bat', 'config.example.json'):
                shutil.copy2(source/name, root/name)
            # Local pip module makes the setup test completely offline.
            (root/'pip.py').write_text('import sys\nassert sys.argv[1:] == ["install", "-r", "requirements.txt"]\n')
            (root/'radio.py').write_text(
                'import json, sys\nfrom pathlib import Path\n'
                'with Path("calls.jsonl").open("a") as f: f.write(json.dumps(sys.argv[1:])+"\\n")\n'
                'if not sys.argv[1:] and not Path("restarted").exists():\n'
                '    Path("restarted").touch()\n    raise SystemExit(75)\n')
            def run(name):
                result = subprocess.run(['cmd.exe', '/d', '/c', name], cwd=root,
                                        input='', text=True, capture_output=True, timeout=30)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                return result
            run('setup.bat')
            for name in ('Music', 'Advertisements', 'Specials', 'Required Playouts'):
                self.assertTrue((root/name).is_dir())
            self.assertEqual((root/'config.json').read_bytes(), (root/'config.example.json').read_bytes())
            (root/'config.json').write_text('{"private_test_setting": true}')
            run('setup.bat')
            self.assertEqual(json.loads((root/'config.json').read_text()), {'private_test_setting': True})
            run('check.bat')
            run('simulate.bat')
            run('start.bat')
            calls = [json.loads(line) for line in (root/'calls.jsonl').read_text().splitlines()]
            self.assertEqual(calls, [['--check'], ['--simulate'], [], ['--recover']])


if __name__ == '__main__':
    unittest.main()
