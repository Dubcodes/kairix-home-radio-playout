import math
from pathlib import Path
import unittest

from audio_gain import effective_volume, track_gain_db
from configuration import DEFAULTS
from coordinator import Controller
from test_radio import Clock, FakeAudio


class Analysis:
    def __init__(self, result): self.result = result
    def offer(self, path, urgent=False): return False
    def lookup_ready(self, path): return self.result


class PositionedAudio(FakeAudio):
    def __init__(self):
        super().__init__()
        self.pos = 0
    def position(self): return self.pos, 1000


class GainTests(unittest.TestCase):
    def test_loudness_peak_and_invalid_analysis(self):
        self.assertEqual(track_gain_db({'lufs': -10, 'true_peak_dbtp': -2}), -6)
        self.assertEqual(track_gain_db({'lufs': -24, 'true_peak_dbtp': -4}), 0)
        self.assertEqual(track_gain_db({'lufs': -18, 'true_peak_dbtp': 1}), -2)
        self.assertEqual(track_gain_db({'lufs': math.nan, 'true_peak_dbtp': -1}), 0)
        self.assertEqual(track_gain_db(None), 0)

    def test_single_volume_envelope_and_zero(self):
        self.assertEqual(effective_volume(80, 50, -6, .5), 10)
        self.assertEqual(effective_volume(0, 100, -6), 0)
        self.assertLessEqual(effective_volume(100, 100, 20), 100)

    def test_controller_uses_ready_analysis_and_preserves_return_fade(self):
        cfg = dict(DEFAULTS, auto_start=True)
        clock, audio = Clock(), PositionedAudio()
        audio.position = lambda: (audio.pos, 5000)
        c = Controller(cfg, audio, None, clock,
                       analysis=Analysis({'lufs': -10, 'true_peak_dbtp': -2}))
        c.apply_settings({'normalization_enabled': True, 'music_volume': 50,
                          'return_fade_seconds': 2.0})
        c.resume_fade = True
        c.begin('music', Path('test.mp3'))
        self.assertEqual(audio.volume, 0)
        clock.t += 1
        audio.pos += 1000
        c.apply_volume()
        self.assertEqual(audio.volume, 10)
        clock.t += 1
        audio.pos += 1000
        c.apply_volume()
        self.assertEqual(audio.volume, 20)
        c.apply_settings({'volume': 0})
        self.assertEqual(audio.volume, 0)

    def test_interruption_during_attack_or_release(self):
        for pos in (250, 750):
            clock, audio = Clock(), PositionedAudio()
            c = Controller(DEFAULTS, audio, None, clock)
            c.apply_settings({'enabled': True, 'fade_seconds': 2,
                              'music_fade_in_seconds': 1, 'music_fade_out_seconds': 1})
            c.begin('music', Path('sample.wav'))
            audio.pos = pos
            c.apply_volume()
            c.fade_out(clock())
            self.assertEqual(audio.level, 20)
            clock.t += 1
            c.apply_settings({'volume': 40, 'fade_seconds': 10})
            self.assertEqual(audio.level, 5)
            clock.t += 1
            self.assertTrue(c.fade_out(clock()))

    def test_spoken_categories_opt_out(self):
        cfg = dict(DEFAULTS, auto_start=True)
        c = Controller(cfg, FakeAudio(), None, Clock(),
                       analysis=Analysis({'lufs': -8, 'true_peak_dbtp': 2}))
        c.apply_settings({'normalization_enabled': True})
        c.begin('advert', Path('ad.mp3'))
        self.assertEqual(c.track_gain, 0)

    def test_music_start_end_fades_do_not_touch_spoken_categories(self):
        cfg = dict(DEFAULTS, auto_start=True)
        clock, audio = Clock(), PositionedAudio()
        c = Controller(cfg, audio, None, clock)
        c.apply_settings({'music_fade_in_seconds': 1.0,
                          'music_fade_out_seconds': .5})
        c.begin('music', Path('song.mp3'))
        self.assertEqual(audio.level, 0)
        self.assertTrue(audio.intentional_fade)
        clock.t += 4
        c.apply_volume()
        self.assertEqual(audio.level, 0)
        audio.pos = 500
        c.apply_volume()
        self.assertEqual(audio.level, 40)
        clock.t += .5
        audio.pos = 900
        c.apply_volume()
        self.assertEqual(audio.level, 16)
        c.stop_audio('complete')
        c.begin('advert', Path('tight-ad.mp3'))
        self.assertEqual(audio.level, 80)
        self.assertFalse(audio.intentional_fade)


if __name__ == '__main__': unittest.main()
