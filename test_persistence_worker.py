from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from configuration import DEFAULTS
from coordinator import Controller
from operational import Settings
from persistence import PeriodicWriter, atomic_json, read_json
from test_radio import Clock, FakeAudio


class PersistenceWorkerTests(unittest.TestCase):
    def test_one_blocked_writer_does_not_block_controller_or_spawn_replacements(self):
        entered, release = threading.Event(), threading.Event()
        class SlowStore:
            def flush(self):
                entered.set()
                release.wait(3)
        writer = PeriodicWriter(SlowStore())
        self.assertTrue(entered.wait(2))
        cfg = dict(DEFAULTS, auto_start=True, music_folders=[], advert_folders=[])
        controller = Controller(cfg, FakeAudio(), None, Clock())
        start = time.monotonic()
        controller.tick()
        self.assertLess(time.monotonic() - start, .2)
        self.assertFalse(writer.close(timeout=.05))
        self.assertEqual(sum(t.name == 'radio-persistence' for t in threading.enumerate()), 1)
        release.set()
        self.assertTrue(writer.close(timeout=2))
        controller.close()

    def test_settings_update_during_slow_snapshot_write_keeps_new_value(self):
        with tempfile.TemporaryDirectory() as root:
            clock = Clock()
            path = Path(root)/'settings.json'
            settings = Settings(DEFAULTS, path, clock=clock)
            settings.update({'volume': 70})
            clock.t += 6
            entered, release = threading.Event(), threading.Event()
            def slow_write(*args, **kwargs):
                entered.set()
                release.wait(3)
                return atomic_json(*args, **kwargs)
            with patch('operational.atomic_json', side_effect=slow_write):
                thread = threading.Thread(target=settings.flush)
                thread.start()
                self.assertTrue(entered.wait(2))
                start = time.monotonic()
                settings.update({'volume': 40})
                self.assertLess(time.monotonic()-start, .2)
                release.set()
                thread.join(2)
                self.assertFalse(thread.is_alive())
            settings.flush(force=True)
            self.assertEqual(read_json(path)['overrides']['volume'], 40)


if __name__ == '__main__': unittest.main()
