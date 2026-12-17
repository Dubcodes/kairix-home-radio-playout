import tempfile
import unittest
from pathlib import Path
from radio import Controller, Rotation, Scheduler

class Clock:
    t = 100
    def __call__(self): return self.t

class FakeAudio:
    volume = 80
    def __init__(self): self.path=None; self.done=False; self.level=80
    def play(self, p): self.path=p; self.done=False; self.level=self.volume
    def stop(self): self.path=None
    def finished(self): return self.done
    def set_volume(self,v): self.level=v
    def position(self): return (0,1000)
    def sync_volume(self): pass

class FakeScheduler:
    def __init__(self): self.state='idle'; self.failed=False; self.calls=0; self.command_error=False
    def status(self):
        if self.failed: raise OSError('offline')
        return {'status':self.state,'step':'show'}
    def select(self): return {'name':'show','id':'1'}
    def start(self,step):
        self.calls+=1
        if self.command_error: raise TimeoutError('unknown result')
        self.state='playing'

class Tests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        root=Path(self.tmp.name)
        for name in ('music','advert'):
            (root/name).mkdir()
            for i in range(3): (root/name/f'{i}.mp3').touch()
        self.cfg=dict(music_folder=root/'music',advert_folder=root/'advert',music_per_cycle=[2,2],advert_per_cycle=[1,1],volume=80,fade_seconds=1,finish_advert=True,show_cooldown_seconds=120,poll_seconds=.5,auto_start=True)
        self.clock=Clock(); self.audio=FakeAudio(); self.s=FakeScheduler(); self.c=Controller(self.cfg,self.audio,self.s,self.clock)
    def tick(self,dt=0): self.clock.t+=dt; self.c.tick()
    def test_rotation_and_rescan(self):
        r=Rotation(self.cfg); picks=[r.next() for _ in range(3)]
        self.assertEqual([k for k,p in picks],['music','music','advert']); self.assertNotEqual(picks[0][1],picks[1][1])
        (self.cfg['music_folder']/'new.mp3').touch(); r.next(); self.assertEqual(r.counts['music'],4)
    def test_empty_category(self):
        for p in self.cfg['advert_folder'].iterdir(): p.unlink()
        r=Rotation(self.cfg); self.assertTrue(all(r.next()[0]=='music' for _ in range(8)))
    def test_completed_track_starts_next_without_retry_delay(self):
        self.c.scheduler = None
        self.tick()
        self.audio.done = True
        self.tick()
        self.assertIsNotNone(self.audio.path)
        self.assertLessEqual(self.c.retry_at, self.clock.t)
    def test_fade_resume_and_cooldown(self):
        self.tick(); self.c.command('viewer_show'); self.tick(); self.assertEqual(self.c.mode,'fading')
        self.tick(.5); self.assertEqual(self.audio.level,40); self.tick(.5); self.assertIsNone(self.audio.path); self.assertEqual(self.s.calls,1)
        self.tick(.5); self.assertEqual(self.c.mode,'show'); self.c.command('play_show'); self.assertFalse(self.c.pending)
        self.s.state='idle'; self.tick(.5); self.assertIsNone(self.audio.path); self.tick(.5); self.assertIsNotNone(self.audio.path); self.assertEqual(self.audio.level,80)
        self.c.command('viewer_show'); self.assertFalse(self.c.pending)
    def test_ad_finishes(self):
        self.c.rotation.kind='advert'; self.tick(); self.c.command('play_show'); self.tick(.5)
        self.assertEqual(self.c.mode,'show_queued'); self.assertEqual(self.s.calls,0); self.assertEqual(self.audio.level,80)
        self.audio.done=True; self.tick(.5); self.assertEqual(self.s.calls,1); self.assertIsNone(self.audio.path)
    def test_observed_show_history_requires_two_idle_reads(self):
        from unittest.mock import Mock
        history = self.c.history = Mock()
        self.s.state = 'playing'
        self.tick()
        self.tick(.5)
        self.s.state = 'idle'
        self.tick(.5)
        history.record_event.assert_called_once_with('show', 'show', 'observed_active')
        self.tick(.5)
        history.record_event.assert_called_with('show', 'show', 'returned_idle')

    def test_external_show_and_offline(self):
        self.tick(); self.s.state='playing'; self.tick(.5); self.assertIsNone(self.audio.path)
        self.s.failed=True; self.tick(1); self.assertIsNone(self.audio.path)
        self.s.failed=False; self.s.state='idle'; self.tick(.5); self.tick(.5); self.assertIsNotNone(self.audio.path)
    def test_command_timeout(self):
        self.tick(); self.s.command_error=True; self.c.command('play_show'); self.tick(); self.tick(1); self.tick(1)
        self.assertIsNone(self.audio.path); self.tick(8); self.assertIsNotNone(self.audio.path)
    def test_stop_cancels_queued(self):
        self.c.rotation.kind='advert'; self.tick(); self.c.command('play_show'); self.tick(.5); self.c.command('stop'); self.tick(.5)
        self.assertFalse(self.c.pending); self.assertIsNone(self.audio.path); self.assertEqual(self.s.calls,0)
    def test_api_uses_fresh_ids(self):
        scheduler=Scheduler({'url':'http://localhost','playlist':'Christmas Shows'}); calls=[]
        def request(endpoint,params):
            calls.append((endpoint,params))
            if params.get('Query')=='GetPlayLists': return {'playlists':[{'name':'Christmas Shows','id':'22'}]}
            if params.get('Query')=='GetPlayingStatus': return {'status':'idle'}
            return {'result':'ok'}
        scheduler.request=request; scheduler.start({'name':'a,b','id':'33'})
        self.assertEqual(calls[-1][1]['Parameters'],'id:22,id:33')


class PlaybackProgressTests(unittest.TestCase):
    def test_stalled_playing_and_buffering(self):
        from radio import Audio
        from types import SimpleNamespace
        from unittest.mock import patch
        states = SimpleNamespace(Ended=1, Error=2, NothingSpecial=3, Opening=4, Stopped=5, Playing=6, Buffering=7, Paused=8)
        for state in (states.Playing, states.Buffering, states.Paused):
            with self.subTest(state=state):
                a = Audio.__new__(Audio)
                a.vlc = SimpleNamespace(State=states)
                a.player = SimpleNamespace(get_state=lambda:state, get_time=lambda:4000)
                a.started=a.progress_at=100
                a.progress_check_at=0
                a.last_position=-1
                with patch('radio.time.monotonic', return_value=100): self.assertFalse(a.finished())
                with patch('radio.time.monotonic', return_value=119): self.assertFalse(a.finished())
                with patch('radio.time.monotonic', return_value=120): self.assertTrue(a.finished())
    def test_advancing_track_not_skipped(self):
        from radio import Audio
        from types import SimpleNamespace
        from unittest.mock import patch
        states = SimpleNamespace(Ended=1, Error=2, NothingSpecial=3, Opening=4, Stopped=5, Playing=6)
        a=Audio.__new__(Audio); a.vlc=SimpleNamespace(State=states)
        pos=[0]
        a.player=SimpleNamespace(get_state=lambda:states.Playing,get_time=lambda:pos[0])
        a.started=a.progress_at=100; a.progress_check_at=0; a.last_position=-1
        for t in range(100, 160):
            pos[0]+=1000
            with patch('radio.time.monotonic', return_value=t): self.assertFalse(a.finished())

if __name__ == "__main__": unittest.main()
