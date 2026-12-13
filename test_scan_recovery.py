import json
import subprocess
import tempfile
import time
import sys
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from library import LibraryIndex


class ScanRecoveryTests(unittest.TestCase):
    def make(self):
        with patch('library.threading.Thread.start'):
            return LibraryIndex({'music_folders': ['Music'], 'library_scan_seconds': .01}, isolated=True)

    def test_timeout_reaps_child_and_later_scan_recovers(self):
        index = self.make()
        child = Mock()
        child.communicate.side_effect = subprocess.TimeoutExpired('scan', .2)
        with patch('library.subprocess.Popen', return_value=child), \
                patch('library.time.monotonic', side_effect=[0, 3]):
            result = index._scan('music')
        self.assertFalse(result.complete)
        child.kill.assert_called_once()
        child.wait.assert_called_once_with(timeout=1)
        self.assertIsNone(index._process)
        child = Mock(returncode=0)
        child.communicate.return_value = ('{"files": ["track.mp3"], "complete": true, "diagnostics": []}', '')
        with patch('library.subprocess.Popen', return_value=child):
            result = index._scan('music')
        self.assertTrue(result.complete)
        self.assertEqual(result.files, (Path('track.mp3'),))

    def test_failed_termination_prevents_replacement_processes(self):
        index = self.make()
        child = Mock()
        child.communicate.side_effect = subprocess.TimeoutExpired('scan', .2)
        child.wait.side_effect = subprocess.TimeoutExpired('wait', 1)
        child.poll.return_value = None
        with patch('library.subprocess.Popen', return_value=child) as spawn, \
                patch('library.time.monotonic', side_effect=[0, 3]):
            self.assertFalse(index._scan('music').complete)
            for _ in range(10): self.assertFalse(index._scan('music').complete)
            self.assertEqual(spawn.call_count, 1)

    def test_actual_isolated_scan_unicode_and_no_native_dependencies(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            file = root/'Māori, example.mp3'
            file.touch()
            index = self.make()
            index.config['music_folders'] = [str(root)]
            index.config['library_scan_seconds'] = 5
            result = index._scan('music')
            self.assertTrue(result.complete, result.diagnostics)
            self.assertEqual(result.files, (file,))
            self.assertIsNone(index._process)

    def test_actual_hung_child_is_killed_and_next_scan_runs(self):
        index = self.make()
        spawn = subprocess.Popen
        child = []
        def hang(*args, **kwargs):
            process = spawn([sys.executable, '-c', 'import time; time.sleep(60)'], **kwargs)
            child.append(process)
            return process
        began = time.monotonic()
        with patch('library.subprocess.Popen', side_effect=hang):
            self.assertFalse(index._scan('music').complete)
        self.assertLess(time.monotonic() - began, 6)
        self.assertIsNotNone(child[0].poll())
        self.assertIsNone(index._process)
        index.config['music_folders'] = []
        self.assertTrue(index._scan('music').complete)


if __name__ == '__main__': unittest.main()
