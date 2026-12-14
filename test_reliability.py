from pathlib import Path
import tempfile
import unittest

from radio import Watchdog
from configuration import DEFAULTS, normalize
from coordinator import Controller
from test_radio import Clock, FakeAudio


class ReliabilityTests(unittest.TestCase):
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
