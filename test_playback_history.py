from pathlib import Path
import csv
import sqlite3
import tempfile
import unittest

from playback_history import PlaybackHistory, export_database
from configuration import DEFAULTS
from operational import Settings
from rotation import Rotation
from test_radio import Clock
from test_radio import FakeAudio, FakeScheduler
from coordinator import Controller


class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name)/'history.sqlite'
        self.clock = Clock()
        self.wall = Clock()
        self.wall.t = 1_700_000_000

    def open(self, **kwargs):
        return PlaybackHistory(self.path, clock=self.clock, wall=self.wall,
                               **kwargs)

    def test_batched_persistence_restart_and_export(self):
        h = self.open(recent_limit=2)
        h.start('music', 'first.mp3', title='First')
        h.finish('complete')
        h.flush()
        self.assertEqual(h.snapshot()['history_pending'], 1)
        self.assertEqual(h.db.execute('SELECT count(*) FROM events').fetchone()[0], 0)
        self.clock.t += 60
        h.flush()
        self.assertEqual(h.db.execute('SELECT count(*) FROM events').fetchone()[0], 1)
        h.close()
        h = self.open(recent_limit=2)
        self.assertEqual(list(h.recent), ['first.mp3'])
        out = self.path.with_suffix('.csv')
        h.export(out)
        self.assertIn('First', out.read_text(encoding='utf-8'))
        h.close()

    def test_retention_count_and_corrupt_storage(self):
        h = self.open(max_entries=2, retention_days=1)
        for i in range(4):
            h.start('advert', f'{i}.mp3'); h.finish('complete')
            self.wall.t += 1
        h.flush(force=True)
        self.assertEqual(h.db.execute('SELECT count(*) FROM events').fetchone()[0], 2)
        h.close()
        self.path.unlink()
        self.path.write_bytes(b'corrupt')
        h = self.open()
        self.assertIsNone(h.db)
        h.start('music', 'safe.mp3'); h.finish('complete'); h.flush(force=True)
        self.assertTrue(h.snapshot()['history_error'])
        h.close()

    def test_rotation_avoids_recent_when_alternatives_exist(self):
        root = Path(self.temp.name).resolve()
        files = [root/'one.mp3', root/'two.mp3']
        for p in files: p.touch()
        cfg = dict(DEFAULTS, music_folders=[root], advert_folders=[])
        settings = Settings(cfg)
        settings.update({'repeat_avoidance': True})
        h = self.open()
        try:
            h.recent.append(str(files[0]))
            r = Rotation(cfg, settings=settings, history=h)
            self.assertEqual(r.choose('music'), files[1])
        finally:
            h.close()

    def test_oversized_row_is_dropped_without_poisoning_next_batch(self):
        h = self.open(max_bytes=100000)
        try:
            h.start('music', 'x' * 200000)
            h.finish('complete')
            h.flush(force=True)
            self.assertEqual(h.snapshot()['history_pending'], 0)
            self.assertEqual(h.snapshot()['history_dropped'], 1)
            h.start('music', 'valid.mp3')
            h.finish('complete')
            h.flush(force=True)
            self.assertEqual(h.db.execute('SELECT path FROM events').fetchone(), ('valid.mp3',))
            self.assertLessEqual(self.path.stat().st_size, 100000)
        finally:
            h.close()

    def test_full_database_recovers_and_accepts_new_history(self):
        h = self.open(max_bytes=100000, max_entries=1000)
        try:
            for batch in range(12):
                for index in range(16):
                    h.start('music', f'{batch}-{index}-' + 'x'*800)
                    h.finish('complete')
                h.flush(force=True)
            h.start('music', 'newest.mp3')
            h.finish('complete')
            h.flush(force=True)
            newest = h.db.execute('SELECT path FROM events ORDER BY id DESC LIMIT 1').fetchone()
            self.assertEqual(newest, ('newest.mp3',))
            self.assertFalse(h.pending)
        finally:
            h.close()

    def test_show_request_and_accepted_outcome_are_recorded(self):
        h = PlaybackHistory(None, clock=self.clock, wall=self.wall)
        cfg = dict(DEFAULTS, auto_start=True, music_folders=[], advert_folders=[])
        c = Controller(cfg, FakeAudio(), FakeScheduler(), self.clock, history=h)
        c.tick()
        c.command('play_show')
        c.tick()
        self.assertEqual([(event['category'], event['outcome']) for event in h.pending],
                         [('show', 'requested'), ('show', 'accepted')])
        c.close()

    def test_export_is_read_only_and_escapes_formula_metadata(self):
        out = self.path.with_suffix('.csv')
        with self.assertRaises(FileNotFoundError): export_database(self.path, out)
        self.assertFalse(self.path.exists())
        h = self.open()
        h.start('music', '=bad.mp3', title='=SUM(1,2)', artist=' @external')
        h.finish('complete')
        h.close()
        before = (self.path.read_bytes(), self.path.stat().st_mtime_ns)
        export_database(self.path, out)
        self.assertEqual((self.path.read_bytes(), self.path.stat().st_mtime_ns), before)
        with out.open(newline='', encoding='utf-8') as stream:
            rows = list(csv.DictReader(stream))
        self.assertEqual(rows[0]['title'], "'=SUM(1,2)")
        self.assertEqual(rows[0]['artist'], "' @external")
        self.assertEqual(rows[0]['path'], "'=bad.mp3")
        with self.assertRaises(ValueError): export_database(self.path, self.path)


if __name__ == '__main__': unittest.main()
