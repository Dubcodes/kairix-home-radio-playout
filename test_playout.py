import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from coordinator import Controller
from operational import Settings
from playout import RequiredSchedule
from test_radio import Clock, FakeAudio, FakeScheduler


class ResultAudio(FakeAudio):
    def __init__(self):
        super().__init__()
        self.result = None
        self.length = 1000
        self.position_ms = 0
    def play(self, path):
        super().play(path)
        self.result = None
    def outcome(self): return self.result
    def position(self): return self.position_ms, self.length


class PlayoutTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.clock, self.wall = Clock(), Clock()
        self.wall.t = 1700000000
        self.cfg = dict(volume=80, auto_start=True, poll_seconds=.5, fade_seconds=1,
                        finish_advert=True, show_cooldown_seconds=120,
                        music_per_cycle=[1, 1], advert_per_cycle=[1, 1])
        for kind in ('music', 'advert', 'special', 'required'):
            folder = self.root/kind
            folder.mkdir()
            for n in range(2): (folder/f'{n}.mp3').touch()
            self.cfg[kind+'_folders'] = [folder]
        self.settings = Settings(self.cfg, clock=self.clock)
        self.record = self.root/'Data/required.json'
        self.required = RequiredSchedule(self.settings, self.record, clock=self.clock, wall=self.wall)
        self.audio = ResultAudio()
        self.c = Controller(self.cfg, self.audio, None, self.clock, settings=self.settings, required=self.required)

    def tick(self, seconds=0, wall=None):
        self.clock.t += seconds
        self.wall.t += seconds if wall is None else wall
        self.c.tick()

    def enable(self, **changes):
        profile = {'required_enabled': True, 'required_target_seconds': 100,
                   'required_max_seconds': 120, 'required_reserve_seconds': 5,
                   'required_margin_seconds': 2}
        profile.update(changes)
        self.c.command('settings', profile)

    def finish(self):
        self.audio.result = 'complete'
        self.tick(.1)

    def test_measured_budget_filters_spoken_clips(self):
        from unittest.mock import Mock
        self.enable(required_on_start=False, special_enabled=True)
        self.c.analysis = Mock()
        self.c.analysis.lookup_ready.side_effect = lambda p: {'duration': 15 if p.parent.name == 'required' else 30}
        self.c.command('play_special')
        self.tick(80)
        self.assertEqual(self.required.reserve(), 17)
        self.assertEqual(self.c.kind, 'music')
        self.finish()
        self.assertEqual(self.c.kind, 'music')

    def test_show_selection_survives_required_and_refreshes(self):
        from unittest.mock import Mock
        scheduler = self.c.scheduler = FakeScheduler()
        scheduler.select = Mock(return_value={'name':'a','id':1,'lengthms':'40000'})
        scheduler.refresh = Mock(side_effect=lambda step: dict(step, id=2))
        self.enable(required_on_start=False)
        self.tick(80)
        self.c.command('play_show')
        self.tick()
        self.tick(1)
        self.tick()
        self.assertEqual(self.c.kind, 'required')
        scheduler.refresh.side_effect = ValueError('sequence removed')
        self.finish()
        scheduler.select.assert_called_once()
        self.assertEqual(scheduler.calls, 0)
        self.assertFalse(self.c.pending)

    def test_retry_leaves_time_for_fade_and_completion(self):
        self.enable(required_on_start=False)
        self.clock.t += 95
        self.required.fail('failed clip')
        self.assertEqual(self.required.retry_at - self.clock(), 8.5)
        self.clock.t += 31
        self.required.fail('still unavailable')
        self.assertEqual(self.required.retry_at - self.clock(), 5)

    def test_duration_formats(self):
        from playout import show_duration
        from radio import SimScheduler
        for step in ({'lengthms':'158450','length':'0:10'}, {'lengthms':158450},
                     {'length':'2:38.450'}, {'length':'00:02:38.45'}):
            self.assertAlmostEqual(show_duration(step, 999), 158.45)
        self.assertEqual(show_duration(SimScheduler().select(), 999), 10)
        for bad in (True, None, -1, float('inf'), 'nan', '1:60', '2:99:00', '24:00:01', '0:00', '1e5', 999999999):
            self.assertEqual(show_duration({'lengthms':bad,'length':bad}, 999), 999)

    def test_start_complete_persist_restart_and_no_extra_writes(self):
        self.enable()
        self.tick()
        self.assertEqual(self.c.kind, 'required')
        with patch('playout.atomic_json', wraps=__import__('playout').atomic_json) as write:
            self.finish()
            self.assertEqual(write.call_count, 1)
            for _ in range(20): self.tick(.1)
            self.assertEqual(write.call_count, 1)
        last = self.required.last_success
        restored = RequiredSchedule(self.settings, self.record, clock=self.clock, wall=self.wall)
        self.assertEqual(restored.last_success, last)
        self.assertFalse(restored.due())
        self.assertIsNotNone(restored.snapshot()['required_next_due_utc'])

    def test_start_disabled_waits_interval_and_restart_does_not_reset_it(self):
        self.enable(required_on_start=False)
        self.tick()
        self.assertEqual(self.c.kind, 'music')
        self.clock.t += 101
        self.wall.t += 101
        restored = RequiredSchedule(self.settings, self.record, clock=self.clock, wall=self.wall)
        restored.start()
        self.assertTrue(restored.due())
        self.assertIsNone(restored.last_success)

    def test_failed_skipped_muted_interrupted_and_stalled_not_success(self):
        self.enable()
        self.tick()
        self.audio.result = 'failed'
        self.tick(.1)
        self.assertIsNone(self.required.last_success)
        self.assertTrue(self.required.error)
        self.tick(31)
        self.c.command('skip')
        self.assertIsNone(self.required.last_success)
        self.tick(31)
        self.c.command('volume', 0)
        self.audio.result = 'complete'
        self.tick(.1)
        self.assertIsNone(self.required.last_success)
        self.c.command('volume', 80)
        self.tick(31)
        self.c.command('stop')
        self.assertIsNone(self.required.last_success)

    def test_zero_volume_does_not_hammer_and_manual_duplicates_coalesce(self):
        self.enable(required_volume=0)
        for _ in range(20): self.c.command('play_required')
        self.tick()
        self.assertNotEqual(self.c.kind, 'required')
        self.assertEqual(self.c.manual, {'required'})
        self.assertEqual(self.required.retry_at, self.clock() + 30)
        self.c.command('required_volume', 100)
        self.tick(31)
        self.tick(1)
        self.assertEqual(self.c.kind, 'required')
        self.finish()
        self.assertNotIn('required', self.c.manual)

    def test_clock_rollback_forward_jump_sleep_and_future_record(self):
        self.enable(required_on_start=False)
        self.tick(101, wall=-3600)
        self.assertTrue(self.required.due())
        self.tick(0, wall=7200)
        self.assertTrue(self.required.snapshot()['required_overdue'])
        self.record.write_text(json.dumps({'schema_version': 1, 'started_utc': self.wall()+100, 'last_success_utc': self.wall()+100}))
        future = RequiredSchedule(self.settings, self.record, clock=self.clock, wall=self.wall)
        self.assertTrue(future.due())

    def test_corrupt_completion_record_forces_prompt_even_start_option_off(self):
        self.enable(required_on_start=False)
        self.record.write_text('{')
        recovered = RequiredSchedule(self.settings, self.record, clock=self.clock, wall=self.wall)
        recovered.start()
        self.assertTrue(recovered.due())
        self.assertTrue(RequiredSchedule(self.settings, self.record, clock=self.clock, wall=self.wall).due())

    def test_deadline_interrupts_long_music_but_finishes_safe_short_music(self):
        self.enable(required_on_start=False)
        self.tick()
        self.audio.length = 1000000
        self.tick(100)
        self.assertEqual(self.c.mode, 'fading')
        self.tick(1)
        self.assertEqual(self.c.kind, 'required')
        self.finish()
        self.tick(.3)
        self.c.stop_audio()
        self.c.rotation.kind = 'music'
        self.tick()
        self.audio.length = 1000
        self.tick(100)
        self.assertEqual(self.c.kind, 'music')
        self.finish()
        self.assertEqual(self.c.kind, 'required')

    def test_ads_and_specials_finish_even_when_overdue(self):
        self.enable(required_on_start=False, special_enabled=True)
        self.c.command('play_special')
        self.tick()
        self.assertEqual(self.c.kind, 'special')
        self.tick(121)
        self.assertEqual(self.c.kind, 'special')
        self.assertTrue(self.required.snapshot()['required_overdue'])
        self.finish()
        self.assertEqual(self.c.kind, 'required')

    def test_empty_required_library_retries_and_keeps_radio_running(self):
        for file in (self.root/'required').iterdir(): file.unlink()
        self.enable()
        self.tick()
        self.assertEqual(self.c.kind, 'music')
        retry = self.required.retry_at
        for _ in range(10): self.tick(.1)
        self.assertEqual(self.required.retry_at, retry)
        self.assertTrue(self.required.error)

    def test_special_periodic_manual_and_no_repeat(self):
        self.c.command('settings', {'music_enabled': False, 'advert_enabled': False,
                                   'special_enabled': True, 'special_periodic': True, 'special_interval_seconds': 10})
        self.tick()
        self.assertEqual(self.c.mode, 'radio_idle')
        self.tick(10)
        first = self.c.track
        self.assertEqual(self.c.kind, 'special')
        for _ in range(20): self.c.command('play_special')
        self.assertNotIn('special', self.c.manual)
        self.finish()
        self.tick(10)
        self.assertEqual(self.c.kind, 'special')
        self.assertNotEqual(first, self.c.track)
        self.assertIsNone(self.required.last_success)

    def test_category_disable_at_boundary_atomic_ratios_and_volumes(self):
        self.tick()
        self.c.command('settings', {'music_enabled': False, 'music_min': 8, 'music_max': 9,
                                   'advert_min': 1, 'advert_max': 1, 'advert_volume': 50})
        self.assertEqual(self.c.kind, 'music')
        self.finish()
        self.tick(.3)
        self.assertEqual(self.c.kind, 'advert')
        self.assertEqual(self.audio.level, 40)
        self.c.command('volume', 60)
        self.assertEqual(self.audio.level, 30)
        self.c.command('settings', {'music_min': 99})
        self.assertEqual(self.c.values['music_min'], 8)

    def test_required_priority_over_show_and_external_show_protection(self):
        scheduler = FakeScheduler()
        self.c.scheduler = scheduler
        self.enable()
        self.tick()
        self.c.command('play_show')
        self.tick(.5)
        self.assertEqual(scheduler.calls, 0)
        self.finish()
        self.tick(.5)
        # Default unknown show budget is larger than this short test deadline.
        self.assertEqual(scheduler.calls, 0)
        self.c.command('unknown_show_seconds', 10)
        self.c.command('play_show')
        self.tick()
        self.tick(1)
        self.assertEqual(scheduler.calls, 1)
        self.tick(121)
        self.assertEqual(self.c.mode, 'show')
        self.assertIsNone(self.c.track)
        self.assertTrue(self.required.snapshot()['required_overdue'])
        scheduler.state = 'idle'
        self.tick(.5)
        self.assertIsNone(self.c.track)
        self.tick(.5)
        self.assertEqual(self.c.kind, 'required')

    def test_refresh_latency_cannot_trigger_another_required_cycle(self):
        scheduler = self.c.scheduler = FakeScheduler()
        scheduler.select = lambda: {'name': 'tight', 'id': '1', 'duration_seconds': 112}
        def slow_refresh(step):
            self.clock.t += 2
            return step
        scheduler.refresh = slow_refresh
        self.enable(required_on_start=False)
        self.tick(10)
        self.c.command('play_show')
        self.tick()
        self.tick(1)
        self.tick()
        self.assertEqual(self.c.kind, 'required')
        self.finish()
        self.assertFalse(self.c.pending)
        self.assertFalse(self.c.manual)
        self.assertEqual(scheduler.calls, 0)
        self.assertIn('cannot fit', self.c.error)

    def test_show_duration_deferral_does_not_repeat_required_forever(self):
        scheduler = FakeScheduler()
        scheduler.select = lambda: {'name': 'long show', 'id': '1', 'duration_seconds': 200}
        self.c.scheduler = scheduler
        self.enable()
        self.tick()
        self.finish()
        self.c.command('play_show')
        self.tick()
        # A completed required clip now starts the next track immediately;
        # allow its normal interruption fade before checking show deferral.
        self.tick(self.c.values['fade_seconds'])
        self.assertEqual(scheduler.calls, 0)
        self.assertFalse(self.c.pending)
        self.assertNotIn('required', self.c.manual)

    def test_return_fade_multiplies_category_volume_and_never_fades_speech(self):
        self.c.command('settings', {'return_fade_seconds': 2, 'music_volume': 50})
        self.c.resume_fade = True
        self.tick()
        self.assertEqual(self.audio.level, 0)
        self.audio.length = 5000
        self.audio.position_ms = 1000
        self.tick(1)
        self.assertEqual(self.audio.level, 20)
        self.audio.position_ms = 2000
        self.tick(1)
        self.assertEqual(self.audio.level, 40)
        self.c.stop_audio()
        self.c.resume_fade = True
        self.c.rotation.kind = 'advert'
        self.tick()
        self.assertEqual(self.audio.level, 80)

    def test_completion_disk_failure_retries_without_falsifying_success(self):
        self.enable()
        self.tick()
        with patch('playout.atomic_json', side_effect=OSError('disk full')) as write:
            self.finish()
            self.assertIsNotNone(self.required.last_success)
            for _ in range(20): self.tick(.1)
            self.assertEqual(write.call_count, 1)
            self.assertTrue(self.required.snapshot()['required_record_pending'])
            self.assertTrue(self.required.error)
        self.tick(5)
        self.assertFalse(self.required.snapshot()['required_record_pending'])
        self.assertEqual(self.required.error, '')
        self.assertEqual(json.loads(self.record.read_text())['last_success_utc'], self.required.last_success)

    def test_known_show_that_would_cross_deadline_gets_required_first(self):
        scheduler = FakeScheduler()
        scheduler.select = lambda: {'name': 'show', 'id': '1', 'duration_seconds': 30}
        self.c.scheduler = scheduler
        self.enable(required_on_start=False)
        self.tick()
        self.tick(90)
        self.c.command('play_show')
        self.tick()
        self.tick(1)
        self.assertEqual(scheduler.calls, 0)
        self.assertIn('required', self.c.manual)
        self.tick()
        self.assertEqual(self.c.kind, 'required')
        self.finish()
        self.assertEqual(scheduler.calls, 1)

    def test_short_external_show_interrupts_required_then_first_safe_resume(self):
        scheduler = FakeScheduler()
        self.c.scheduler = scheduler
        self.enable()
        self.tick()
        scheduler.state = 'playing'
        self.tick(.5)
        self.assertIsNone(self.required.last_success)
        scheduler.state = 'idle'
        self.tick(.5)
        self.assertIsNone(self.c.track)
        self.tick(.5)
        self.assertEqual(self.c.kind, 'required')

    def test_empty_all_categories_is_idle_with_bounded_retries(self):
        for path in self.root.rglob('*.mp3'): path.unlink()
        self.enable(special_enabled=True, special_periodic=True, special_interval_seconds=1)
        self.tick()
        self.assertEqual(self.c.mode, 'radio_idle')
        with patch.object(self.c.rotation, 'next') as choose:
            for _ in range(20): self.tick(.1)
            choose.assert_not_called()

    def test_stop_and_shutdown_flush_settings_and_invalidate_required(self):
        self.settings.path = self.root/'Data/settings.json'
        self.enable()
        self.tick()
        self.c.command('volume', 45)
        self.c.close()
        self.assertIsNone(self.required.last_success)
        self.assertEqual(json.loads(self.settings.path.read_text())['overrides']['volume'], 45)

    def test_long_fade_is_included_before_deadline_reserve(self):
        self.enable(required_on_start=False, required_target_seconds=119, fade_seconds=10)
        self.tick()
        self.audio.length = 1000000
        self.tick(103)
        self.assertEqual(self.c.mode, 'fading')
        self.tick(10)
        self.assertEqual(self.c.kind, 'required')
        self.assertFalse(self.required.snapshot()['required_overdue'])

    def test_forward_then_backward_clock_never_clears_overdue(self):
        self.enable(required_on_start=False)
        self.wall.t += 121
        self.assertTrue(self.required.snapshot()['required_overdue'])
        self.wall.t -= 121
        self.assertTrue(self.required.snapshot()['required_overdue'])

    def test_failed_record_is_not_treated_as_success(self):
        self.enable(required_on_start=False)
        self.record.write_text(json.dumps({'schema_version': 1, 'started_utc': self.wall(),
                                         'last_success_utc': self.wall(), 'last_result': 'failed'}))
        restored = RequiredSchedule(self.settings, self.record, clock=self.clock, wall=self.wall)
        self.assertIsNone(restored.last_success)
        self.assertTrue(restored.due())


if __name__ == '__main__': unittest.main()
