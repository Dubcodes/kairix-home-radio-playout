from pathlib import Path
import tempfile
import unittest

from radio import BoundedFileHandler, Watchdog
import logging
from configuration import DEFAULTS, normalize
from coordinator import Controller
from test_radio import Clock, FakeAudio


class ReliabilityTests(unittest.TestCase):
    def test_partial_startup_unwinds_and_classifies_failures(self):
        from unittest.mock import patch
        from radio import main
        with tempfile.TemporaryDirectory() as root:
            cfg = Path(root)/'config.json'
            cfg.write_text('{}')
            for failure, code in [(ImportError(), 2), (TimeoutError(), 75)]:
                with patch('sys.argv', ['radio.py', '--config', str(cfg)]), \
                     patch('radio.Audio') as audio, patch('radio.disable_quickedit'), \
                     patch('radio.LibraryIndex', side_effect=failure), \
                     patch('radio.Watchdog') as watchdog, patch('radio.logging.basicConfig'), \
                     self.assertLogs('radio'), self.assertRaises(SystemExit) as result:
                    main()
                self.assertEqual(result.exception.code, code)
                audio.return_value.close.assert_called_once()
                watchdog.return_value.stop.set.assert_called_once()


    def test_zero_log_backups_still_bounds_file(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root)/'radio.log'
            handler = BoundedFileHandler(path, maxBytes=100, backupCount=0)
            try:
                for _ in range(100):
                    handler.emit(logging.LogRecord('radio', logging.INFO, '', 0,
                                                   'message ' * 4, (), None))
            finally:
                handler.close()
            self.assertLessEqual(path.stat().st_size, 100)
            self.assertEqual([p.name for p in Path(root).iterdir()], ['radio.log'])

    def test_watchdog_report_rotation_is_bounded(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root)/'watchdog.log'
            watcher = object.__new__(Watchdog)
            watcher.path, watcher.max_bytes, watcher.backups = path, 10, 2
            for n in range(5):
                path.write_text(str(n) * 12, encoding='utf-8')
                watcher.rotate()
            self.assertEqual(sorted(p.name for p in Path(root).iterdir()),
                             ['watchdog.log.1', 'watchdog.log.2'])
            self.assertEqual((Path(root)/'watchdog.log.1').read_text(), '4' * 12)

    def test_diagnostic_uptime_and_config_limits(self):
        cfg = dict(DEFAULTS, auto_start=True)
        normalize(cfg)
        with self.assertRaises(ValueError):
            normalize(dict(cfg, log_backups=100))
        clock = Clock()
        c = Controller(cfg, FakeAudio(), None, clock)
        clock.t += 3.5
        self.assertEqual(c.snapshot()['uptime_seconds'], 3)


if __name__ == '__main__': unittest.main()
