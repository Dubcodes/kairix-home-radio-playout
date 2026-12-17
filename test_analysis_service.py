import json
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import Mock, patch
from configuration import DEFAULTS
from analysis_service import AnalysisService
from coordinator import Controller
from test_radio import FakeAudio, Clock

class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name).resolve(); self.file=self.root/'sample.mp3'; self.file.write_bytes(b'one')
        self.cfg=dict(DEFAULTS, analysis_enabled=True, analysis_queue_limit=2)
        self.db=self.root/'Data/cache.sqlite'
        self.fake=Mock(side_effect=self.analyze)
    def analyze(self,path,**kw):
        from audio_analysis import identity
        return dict(identity(path,kw['parameters']),lufs=-16.,true_peak_dbtp=-2.,loudness_range=3.,duration=2.,leading_silence=0.,trailing_silence=0.,artist='',title='test')
    def service(self):
        with patch('analysis_service.shutil.which',return_value='test-tool'):
            return AnalysisService(self.cfg,self.db,analyzer=self.fake)
    def wait(self,service,n=1):
        limit=time.monotonic()+3
        while service.snapshot()['analysis_completed']<n and time.monotonic()<limit: time.sleep(.01)
        self.assertGreaterEqual(service.snapshot()['analysis_completed'],n)
    def test_discovery_persistence_reuse_and_change(self):
        s=self.service(); s.discover({'music':[self.file,self.file]}); self.wait(s); self.assertEqual(self.fake.call_count,1)
        s.close(); s=self.service(); self.assertIsNotNone(s.lookup(self.file)); self.assertFalse(s.offer(self.file))
        self.file.write_bytes(b'two longer'); self.assertTrue(s.offer(self.file)); self.wait(s); self.assertEqual(self.fake.call_count,2); s.close()
    def test_parameter_invalidation(self):
        s=self.service(); s.offer(self.file); self.wait(s); s.close()
        self.cfg['analysis_silence_db']=-60
        s=self.service(); self.assertIsNone(s.lookup(self.file)); self.assertTrue(s.offer(self.file)); s.close()
    def test_queue_bounded_and_duplicates(self):
        blocker=Mock(side_effect=lambda *a,**k: (time.sleep(.3),self.analyze(*a,**k))[1])
        with patch('analysis_service.shutil.which',return_value='test-tool'):
            s=AnalysisService(self.cfg,self.db,analyzer=blocker)
        self.assertTrue(s.offer(self.file)); self.assertFalse(s.offer(self.file))
        for i in range(10): (self.root/f'{i}.mp3').write_bytes(b'x'); s.offer(self.root/f'{i}.mp3')
        self.assertLessEqual(s.snapshot()['analysis_pending'],3); s.close()
    def test_failure_backoff_and_missing_tool(self):
        self.fake.side_effect=ValueError('bad audio')
        s=self.service(); s.offer(self.file); s.jobs.join(); self.assertFalse(s.offer(self.file)); self.assertEqual(s.snapshot()['analysis_failures'],1); s.close()
        with patch('analysis_service.shutil.which',return_value=None):
            s=AnalysisService(self.cfg,self.db,analyzer=self.fake)
            self.assertFalse(s.available); self.assertFalse(s.offer(self.file)); s.close()
    def test_corrupt_database_and_no_per_tick_writes(self):
        self.db.parent.mkdir(); self.db.write_bytes(b'corrupt SQLite')
        s=self.service(); self.assertTrue(s.snapshot()['analysis_error']); s.close()
        self.db.unlink(); s=self.service(); s.offer(self.file); self.wait(s)
        with patch('analysis_service.time.time',return_value=1):
            s.flush(); size=self.db.stat().st_size
            for i in range(20): s.flush()
            self.assertEqual(self.db.stat().st_size,size)
        s.close()
    def test_offline_library_is_not_pruned_on_refresh(self):
        s=self.service(); s.offer(self.file); self.wait(s); s.close(); self.file.unlink()
        s=self.service(); self.assertIsNotNone(s.lookup(self.file)); s.discover({'music':[]}); self.assertIsNotNone(s.lookup(self.file)); s.close()
    def test_database_page_limit_keeps_metadata_in_memory(self):
        self.cfg['analysis_cache_max_bytes']=100000
        s=self.service()
        with s.lock:
            record=self.analyze(self.file,parameters=s.parameters)
            record['title']='x'*200000
            s.dirty[record['path']]=record
        s.flush(force=True)
        self.assertIn('dropped', s.snapshot()['analysis_error'])
        self.assertLessEqual(self.db.stat().st_size,100000)
        s.close()

    def test_full_cache_recovers_and_persists_new_record(self):
        self.cfg['analysis_cache_max_bytes']=100000
        self.cfg['analysis_cache_entries']=1000
        s=self.service()
        try:
            for batch in range(12):
                with s.lock:
                    for index in range(16):
                        key=f'file-{batch}-{index}'
                        record=self.analyze(self.file,parameters=s.parameters)
                        record['path']=key; record['title']='x'*800
                        s.dirty[key]=record
                s.flush(force=True)
            with s.lock:
                record=self.analyze(self.file,parameters=s.parameters)
                record['path']='newest'; s.dirty['newest']=record
            s.flush(force=True)
            self.assertEqual(s._connection.execute(
                'SELECT path FROM analysis WHERE path=?', ('newest',)).fetchone(), ('newest',))
        finally:
            s.close()

    def test_failure_index_and_corrupt_cached_shape_are_bounded(self):
        self.cfg['analysis_cache_entries']=2
        self.fake.side_effect=ValueError('bad')
        s=self.service()
        for number in range(6):
            path=self.root/f'{number}.mp3'; path.write_bytes(b'a')
            s.offer(path); s.jobs.join()
        self.assertLessEqual(len(s.failures),2)
        s.close()
        with closing(sqlite3.connect(self.db)) as db:
            db.execute('INSERT OR REPLACE INTO analysis(path,data,touched) VALUES(?,?,?)',
                       ('invalid','[]',time.time()))
            db.commit()
        s=self.service()
        self.assertIsNone(s.lookup('invalid'))
        s.close()
    def test_slow_analysis_does_not_block_playback(self):
        blocker=Mock(side_effect=lambda *a,**k: (time.sleep(.4),self.analyze(*a,**k))[1])
        with patch('analysis_service.shutil.which',return_value='test-tool'):
            s=AnalysisService(self.cfg,self.db,analyzer=blocker)
        cfg=dict(DEFAULTS, auto_start=True, music_folders=[self.root], advert_folders=[])
        clock=Clock(); audio=FakeAudio(); controller=Controller(cfg,audio,None,clock,analysis=s)
        start=time.monotonic(); controller.tick()
        self.assertLess(time.monotonic()-start,.2)
        self.assertIsNotNone(audio.path)
        s.close()

    def test_scan_invalidates_unreadable_and_changed_sources_under_load(self):
        s = self.service()
        self.addCleanup(s.close)
        s.offer(self.file)
        s.jobs.join()
        self.assertIsNotNone(s.lookup_ready(self.file))
        with patch.object(s.jobs, 'full', return_value=True):
            self.file.unlink()
            s.discover({'music': [self.file]})
            self.assertIsNone(s.lookup_ready(self.file))
        self.assertIsNotNone(s.lookup(self.file))

    def test_ready_lookup_never_resolves_and_failed_urgent_invalidates(self):
        s=self.service(); s.offer(self.file); self.wait(s)
        with patch('pathlib.Path.resolve', side_effect=AssertionError('filesystem access')):
            self.assertIsNotNone(s.lookup_ready(self.file))
        self.file.unlink()
        self.assertTrue(s.offer(self.file, urgent=True))
        s.jobs.join()
        self.assertIsNone(s.lookup_ready(self.file))
        s.close()

if __name__=='__main__': unittest.main()
