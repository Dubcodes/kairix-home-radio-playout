import json
import queue
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from pathlib import Path

from radio import Audio, MQTT, Scheduler
from coordinator import Controller
from test_radio import FakeAudio, Clock


class MQTTTests(unittest.TestCase):
    def make(self):
        mqtt = MQTT.__new__(MQTT)
        mqtt.cfg = {}
        mqtt.base, mqtt.uid = 'christmas/radio', 'christmas_radio'
        mqtt.scheduler_enabled = True
        mqtt.client = Mock()
        mqtt.commands = queue.Queue(maxsize=3)
        mqtt.last_snapshot = None
        mqtt.last_publish = 0
        return mqtt

    def message(self, mqtt, key, payload, retain=False):
        mqtt.on_message(None, None, SimpleNamespace(topic=mqtt.base+'/set/'+key, payload=payload, retain=retain))

    def test_atomic_profiles_invalid_retained_and_bounded_queue(self):
        mqtt = self.make()
        for key, payload in [('music_min', b'1.5'), ('enabled', b'yes'), ('settings', b'{'),
                             ('settings', b'[]'), ('settings', b'{"password":"no"}'), ('volume', b'1'*8193)]:
            self.message(mqtt, key, payload)
        self.message(mqtt, 'volume', b'0', retain=True)
        self.assertTrue(mqtt.commands.empty())
        self.message(mqtt, 'volume', b'40.0')
        self.assertEqual(mqtt.commands.get_nowait()[:2], ('volume', 40))
        self.message(mqtt, 'settings', b'{"music_min":5,"music_max":8}')
        cmd, profile, received = mqtt.commands.get_nowait()
        controller = Controller({}, FakeAudio(), None, Clock())
        controller.command(cmd, profile)
        self.assertEqual(controller.values['music_min'], 5)
        self.assertEqual(controller.values['music_max'], 8)
        self.message(mqtt, 'settings', b'{"music_min":99,"volume":0}')
        cmd, profile, received = mqtt.commands.get_nowait()
        controller.command(cmd, profile)
        self.assertEqual(controller.volume, 80)
        for _ in range(1000): self.message(mqtt, 'volume', b'40')
        self.assertLessEqual(mqtt.commands.qsize(), 3)
        self.assertLess(mqtt.tokens, 1)

    def test_reconnection_resubscribes_rediscovers_and_waits_for_main_health(self):
        mqtt = self.make()
        reason = SimpleNamespace(is_failure=False)
        for _ in range(2):
            mqtt.on_connect(mqtt.client, None, None, reason, None)
        subscriptions = [call.args[0] for call in mqtt.client.subscribe.call_args_list]
        self.assertEqual(subscriptions.count('christmas/radio/set/+'), 2)
        configs = {call.args[0]: call.args[1] for call in mqtt.client.publish.call_args_list}
        self.assertEqual(configs['christmas/radio/availability'], 'offline')
        volume = json.loads(configs['homeassistant/number/christmas_radio/volume/config'])
        self.assertEqual(volume['name'], 'VLC master volume — radio player only')
        self.assertEqual(volume['unique_id'], 'christmas_radio_volume')
        mqtt.publish({'volume': 80})
        mqtt.client.publish.assert_any_call('christmas/radio/availability', 'online', qos=1, retain=True)

    def test_progress_is_opt_in_and_unchanged_state_only_heartbeats(self):
        mqtt = self.make()
        with patch('radio.time.monotonic', return_value=100):
            mqtt.publish({'volume': 80, 'position_ms': 10})
            mqtt.publish({'volume': 80, 'position_ms': 20})
        self.assertEqual(mqtt.client.publish.call_count, 2)
        with patch('radio.time.monotonic', return_value=130):
            mqtt.publish({'volume': 80, 'position_ms': 30})
        self.assertEqual(mqtt.client.publish.call_count, 4)

    def test_discovery_progress_opt_in_and_uptime_bucket(self):
        mqtt = self.make()
        mqtt.cfg = {'publish_progress': True}
        mqtt.discover()
        configs = {call.args[0]: call.args[1] for call in mqtt.client.publish.call_args_list}
        self.assertIn('homeassistant/sensor/christmas_radio/position_ms/config', configs)
        self.assertIn('homeassistant/sensor/christmas_radio/title/config', configs)
        self.assertIn('homeassistant/number/christmas_radio/normalization_target_lufs/config', configs)
        mqtt.client.reset_mock()
        mqtt.cfg = {}
        with patch('radio.time.monotonic', return_value=100):
            mqtt.publish({'volume': 80, 'uptime_seconds': 11})
            mqtt.publish({'volume': 80, 'uptime_seconds': 12})
        self.assertEqual(mqtt.client.publish.call_count, 2)


class SchedulerBoundsTests(unittest.TestCase):
    def test_response_size_and_deadline_are_bounded(self):
        class Response:
            def __init__(self, chunk, delay=0): self.chunk, self.delay = chunk, delay
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def read(self, size):
                if self.delay:
                    import time
                    time.sleep(self.delay)
                return self.chunk
        scheduler = Scheduler({'url':'http://127.0.0.1', 'playlist':'test',
                               'timeout_seconds':.05})
        with patch('radio.urlopen', return_value=Response(b'x'*8192)):
            with self.assertRaisesRegex(ValueError, '1 MiB'):
                scheduler.request('status', {})
        with patch('radio.urlopen', return_value=Response(b'{', .06)):
            with self.assertRaises(TimeoutError): scheduler.request('status', {})


class OutcomeTests(unittest.TestCase):
    def make(self, state):
        audio = Audio.__new__(Audio)
        audio.vlc = SimpleNamespace(State=SimpleNamespace(Ended=1, Error=2, NothingSpecial=3, Opening=4, Stopped=5, Playing=6))
        audio.player = Mock()
        audio.player.get_state.return_value = state
        audio.player.audio_get_volume.return_value = 80
        audio.player.audio_get_mute.return_value = 0
        return audio

    def test_only_observed_audible_end_counts_as_complete(self):
        audio = self.make(1)
        self.assertEqual(audio.outcome(), 'failed')
        audio.player.get_state.return_value = 6
        self.assertTrue(audio.audible())
        audio.player.get_state.return_value = 1
        self.assertEqual(audio.outcome(), 'complete')
        audio.player.get_state.return_value = 2
        self.assertEqual(audio.outcome(), 'failed')

    def test_muted_segment_is_not_success_even_if_end_arrives(self):
        audio = self.make(6)
        audio.audible()
        audio.player.audio_get_volume.return_value = 0
        self.assertFalse(audio.audible())
        audio.player.get_state.return_value = 1
        self.assertEqual(audio.outcome(), 'failed')

    def test_intentional_music_fade_mute_is_not_a_playback_failure(self):
        audio = self.make(6)
        audio.intentional_fade = True
        audio.player.audio_get_volume.return_value = 0
        self.assertFalse(audio.audible())
        audio.intentional_fade = False
        audio.player.audio_get_volume.return_value = 80
        self.assertTrue(audio.audible())
        audio.player.get_state.return_value = 1
        self.assertEqual(audio.outcome(), 'complete')

    def test_audio_play_uses_canonical_library_path_without_resolve(self):
        audio = Audio.__new__(Audio)
        audio.instance = Mock()
        audio.player = Mock()
        audio.media = None
        audio.device = ''
        audio.volume = 80
        audio.player.play.return_value = 0
        path = Path('canonical-song.mp3')
        with patch('pathlib.Path.resolve', side_effect=AssertionError('filesystem access')):
            audio.play(path)
        audio.instance.media_new_path.assert_called_once_with(str(path))




if __name__ == '__main__': unittest.main()
