"""Offline integration coverage; never instantiate native audio or a real broker."""
import io
import json
import os
from pathlib import Path
import queue
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from configuration import DEFAULTS, FOLDERS, load_config, normalize
from library import LibraryIndex, ScanResult, scan_folders
from radio import Audio, Controller, MQTT, Rotation, main
from test_radio import Clock, FakeAudio


class TemporaryProject(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        # Windows CI may supply an 8.3 alias; the public APIs return canonical paths.
        self.root = Path(self.tmp.name).resolve()
        self.path = self.root / 'config.json'

    def config(self, raw):
        self.path.write_text(json.dumps(raw, ensure_ascii=False), encoding='utf-8')
        return self.path

    def audio_file(self, name):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
        return path


class ConfigurationTests(TemporaryProject):
    def test_fresh_defaults_and_folders(self):
        cfg = load_config(self.config({}), create_folders=True)
        self.assertFalse(cfg['xschedule']['enabled'])
        self.assertFalse(cfg['mqtt']['enabled'])
        for kind, folder in FOLDERS.items():
            self.assertEqual(cfg[kind + '_folders'], [self.root / folder])
            self.assertTrue((self.root / folder).is_dir())

    def test_legacy_migration_preserves_settings_unknown_fields_and_original_bytes(self):
        raw = {'music_folder': 'Music, Māori', 'advert_folder': 'Ads',
               'music_per_cycle': [3, 4], 'advert_per_cycle': [1, 1],
               'xschedule': {'url': 'http://test.invalid', 'playlist': 'Example'},
               'mqtt': {'enabled': True, 'password': 'test-only-placeholder'},
               'future_setting': {'kept': True}}
        self.config(raw)
        original = self.path.read_bytes()
        cfg = load_config(self.path, migrate=True)
        self.assertEqual(cfg['music_folders'], [self.root / 'Music, Māori'])
        self.assertEqual(cfg['music_per_cycle'], [3, 4])
        self.assertTrue(cfg['xschedule']['enabled'])
        self.assertTrue(cfg['mqtt']['enabled'])
        self.assertEqual(cfg['future_setting'], raw['future_setting'])
        self.assertEqual(self.path.with_name('config.json.bak.1').read_bytes(), original)
        saved = json.loads(self.path.read_text(encoding='utf-8'))
        self.assertEqual(saved['music_folders'], ['Music, Māori'])
        self.assertNotIn('music_folder', saved)
        self.assertEqual(saved['mqtt']['password'], raw['mqtt']['password'])
        with patch('configuration.shutil.copy2') as backup:
            load_config(self.path, migrate=True)
            backup.assert_not_called()

    def test_canonical_paths_win_and_explicit_integration_disable_survives(self):
        cfg = normalize({'music_folder': 'old', 'music_folders': ['new'],
                         'xschedule': {'enabled': False}})
        self.assertEqual(cfg['music_folders'], ['new'])
        self.assertFalse(cfg['xschedule']['enabled'])

    def test_read_only_load_and_empty_categories(self):
        self.config({'music_folders': [], 'advert_folders': []})
        before = self.path.read_bytes()
        cfg = load_config(self.path)
        self.assertEqual(cfg['music_folders'], [])
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(list(self.root.iterdir()), [self.path])

    def test_invalid_settings_never_rewrite_config(self):
        for raw in ({'music_folders': ['']}, {'music_folders': ['  ']},
                    {'music_folders': 'a,b'}, {'music_per_cycle': [True, 2]},
                    {'music_per_cycle': [-1, 2]}, {'advert_per_cycle': [2, 1]},
                    {'advert_per_cycle': [1]}, {'volume': float('nan')},
                    {'fade_seconds': float('inf')}, {'schema_version': 999},
                    {'xschedule': {'enabled': 'false'}}, {'mqtt': []}):
            with self.subTest(raw=raw):
                self.config(raw)
                original = self.path.read_bytes()
                with self.assertRaises(ValueError):
                    load_config(self.path, migrate=True)
                self.assertEqual(self.path.read_bytes(), original)

    def test_failed_atomic_replace_keeps_original_and_backup(self):
        self.config({'music_folder': 'old'})
        original = self.path.read_bytes()
        with patch('configuration.os.replace', side_effect=OSError('disk unavailable')):
            with self.assertRaises(OSError):
                load_config(self.path, migrate=True)
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(self.path.with_name('config.json.bak.1').read_bytes(), original)
        self.assertFalse(self.path.with_name('config.json.tmp').exists())

    def test_backups_are_bounded(self):
        for number in range(5):
            self.config({'music_folder': f'library-{number}'})
            load_config(self.path, migrate=True)
        self.assertEqual(len(list(self.root.glob('*.bak.*'))), 3)
        self.assertEqual(json.loads(self.path.with_name('config.json.bak.1').read_text())['music_folder'], 'library-4')

    def test_empty_expanded_path_does_not_migrate(self):
        self.config({'music_folder': '$KAIRIX_TEST_EMPTY'})
        before = self.path.read_bytes()
        with patch.dict(os.environ, {'KAIRIX_TEST_EMPTY': ''}):
            with self.assertRaises(ValueError):
                load_config(self.path, migrate=True)
        self.assertEqual(self.path.read_bytes(), before)


class LibraryTests(TemporaryProject):
    def test_multiple_roots_overlap_case_extensions_and_recursion(self):
        first = self.audio_file('Music/a.MP3')
        nested = self.audio_file('Music/sub/b.wav')
        other = self.audio_file('Other/c.flac')
        self.audio_file('Music/readme.txt')
        result = scan_folders([self.root/'Music', self.root/'Music/sub', self.root/'Other'])
        self.assertTrue(result.complete)
        self.assertEqual(set(result.files), {first, nested, other})
        self.assertEqual(scan_folders([self.root/'Music'], recursive=False).files, (first,))
        if os.name == 'nt':
            self.assertEqual(scan_folders([self.root/'Music', self.root/'MUSIC']).files, (first, nested))

    def test_symlink_cycle_and_file_alias_deduplication(self):
        first = self.audio_file('Music/a.mp3')
        try:
            (self.root/'Music/loop').symlink_to(self.root/'Music', target_is_directory=True)
            (self.root/'Music/alias.mp3').symlink_to(first)
        except OSError as exc:
            self.skipTest(f'Host does not allow symlinks: {exc}')
        result = scan_folders([self.root/'Music'])
        self.assertTrue(result.complete)
        self.assertEqual(result.files, (first,))

    def test_missing_empty_denied_paths_and_budget(self):
        first = self.audio_file('Music/a.mp3')
        result = scan_folders(['', self.root/'Missing', self.root/'Music'])
        self.assertFalse(result.complete)
        self.assertEqual(result.files, (first,))
        self.assertEqual(len(result.diagnostics), 2)
        with patch('library.os.scandir', side_effect=PermissionError('denied')):
            self.assertFalse(scan_folders([self.root]).complete)
        self.assertFalse(scan_folders([self.root], max_entries=1).complete)
        with patch('library.time.monotonic', side_effect=[0, 10]):
            self.assertFalse(scan_folders([self.root], seconds=1).complete)

    def make_index(self, cfg):
        # Prevent an implicit worker in tests which drive refresh deterministically.
        with patch('library.threading.Thread.start'):
            return LibraryIndex(cfg)

    def test_refresh_add_remove_and_independent_categories(self):
        paths = {kind: self.audio_file(folder + '/a.mp3') for kind, folder in FOLDERS.items()}
        cfg = load_config(self.config({}))
        index = self.make_index(cfg)
        index.refresh()
        self.assertEqual(index.snapshot(), {kind: (p,) for kind, p in paths.items()})
        stopped = Controller(cfg, FakeAudio(), None, libraries=index)
        self.assertEqual(stopped.snapshot()['required_count'], 1)
        self.assertEqual(stopped.snapshot()['music_count'], 1)
        paths['music'].unlink()
        new = self.audio_file('Music/new.mp3')
        index.refresh()
        self.assertEqual(index.snapshot()['music'], (new,))
        self.assertEqual(index.snapshot()['required'], (paths['required'],))

    def test_incomplete_refresh_preserves_last_index(self):
        first = self.audio_file('Music/a.mp3')
        index = self.make_index(load_config(self.config({})))
        index.refresh()
        with patch('library.scan_folders', return_value=ScanResult((), False, ('offline',))):
            index.refresh()
        self.assertEqual(index.snapshot()['music'], (first,))
        self.assertTrue(index.diagnostics)

    def test_blocked_scan_does_not_block_playback_or_spawn_more_workers(self):
        entered, release = threading.Event(), threading.Event()
        def blocked(*args, **kwargs):
            entered.set()
            release.wait(3)
            return ScanResult((), True, ())
        cfg = load_config(self.config({}))
        with patch('library.scan_folders', side_effect=blocked):
            index = LibraryIndex(cfg)
            try:
                self.assertTrue(entered.wait(1))
                worker = index._worker
                controller = Controller(cfg, FakeAudio(), None, Clock(), libraries=index)
                for _ in range(100):
                    controller.command('start')
                    controller.tick()
                    self.assertEqual(controller.mode, 'radio_idle')
                self.assertIs(index._worker, worker)
            finally:
                index._stop.set()
                release.set()
                index.close()
            self.assertFalse(worker.is_alive())


class StandaloneTests(TemporaryProject):
    def setUp(self):
        super().setUp()
        for folder in ('Music', 'Advertisements'):
            self.audio_file(folder + '/a.mp3')
            self.audio_file(folder + '/b.mp3')
        self.cfg = load_config(self.config({}))

    def test_disabled_scheduler_plays_and_ignores_show_requests(self):
        self.cfg['auto_start'] = True
        audio = FakeAudio()
        with patch('radio.urlopen', side_effect=AssertionError('No network allowed')):
            controller = Controller(self.cfg, audio, None, Clock())
            controller.tick()
            self.assertEqual(controller.mode, 'music')
            controller.command('play_show')
            controller.command('viewer_show')
            self.assertFalse(controller.pending)
            self.assertFalse(controller.snapshot()['xschedule_enabled'])
            self.assertEqual(controller.snapshot()['xschedule'], 'OFF')
            self.assertIsNotNone(audio.path)

    def test_zero_categories_and_no_busy_retry(self):
        for enabled, disabled in [('music', 'advert'), ('advert', 'music')]:
            cfg = dict(self.cfg, **{enabled+'_per_cycle': [1, 1], disabled+'_per_cycle': [0, 0]})
            rotation = Rotation(cfg)
            choices = [rotation.next() for _ in range(20)]
            self.assertEqual({kind for kind, path in choices}, {enabled})
            self.assertTrue(all(choices[i] != choices[i+1] for i in range(19)))
        cfg.update(music_per_cycle=[0, 0], advert_per_cycle=[0, 0], auto_start=True)
        clock = Clock()
        controller = Controller(cfg, FakeAudio(), None, clock)
        controller.tick()
        self.assertEqual(controller.mode, 'radio_idle')
        self.assertEqual(controller.retry_at, clock() + 5)
        with patch.object(controller.rotation, 'next') as next_track:
            controller.tick()
            next_track.assert_not_called()

    def test_check_is_read_only_without_network_or_native_dependencies(self):
        before = self.path.read_bytes()
        with patch('sys.argv', ['radio.py', '--config', str(self.path), '--check']), \
                patch('radio.urlopen', side_effect=AssertionError('No network')), \
                patch('radio.Audio', side_effect=AssertionError('No audio')), \
                patch('sys.stdout', new_callable=io.StringIO) as output:
            main()
        self.assertIn('no API requests made', output.getvalue())
        self.assertEqual(self.path.read_bytes(), before)
        self.assertFalse((self.root/'Specials').exists())
        self.assertFalse(list(self.root.glob('*.log')))

    def test_volume_reconciliation_preserves_fade_then_restores_master(self):
        audio = Audio.__new__(Audio)
        audio.vlc = Mock()
        audio.vlc.State.Playing = 6
        audio.player = Mock()
        audio.player.get_state.return_value = 6
        audio.player.audio_get_volume.return_value = 0
        audio.player.audio_get_mute.return_value = 1
        audio.media = object()
        audio.volume = 80
        audio.set_volume(25)
        audio.sync_volume()
        audio.player.audio_set_volume.assert_called_with(25)
        self.assertEqual(audio.volume, 80)
        audio.set_volume(audio.volume)
        audio.sync_volume()
        audio.player.audio_set_volume.assert_called_with(80)
        audio.player.audio_set_mute.assert_called_with(False)

    def test_mqtt_startup_failure_does_not_prevent_playback(self):
        self.config({'auto_start': True, 'mqtt': {'enabled': True}})
        commands = queue.Queue()
        commands.put(('volume', 0, __import__('time').monotonic() - 16))
        audio = FakeAudio()
        audio.close = Mock()
        index = Mock()
        index.snapshot.return_value = {kind: scan_folders([self.root/folder]).files for kind, folder in FOLDERS.items()}
        index.diagnostics = ()
        played = []
        original_tick = Controller.tick
        def tick(controller):
            original_tick(controller)
            played.append(controller.mode)
            commands.put(('quit', None))
        with patch('sys.argv', ['radio.py', '--config', str(self.path)]), \
                patch('radio.Audio', return_value=audio), \
                patch('radio.LibraryIndex', return_value=index), \
                patch('radio.MQTT', side_effect=ImportError('MQTT dependency missing')), \
                patch('radio.Watchdog'), patch('radio.threading.Thread'), \
                patch('radio.CommandQueue', return_value=commands), \
                patch('radio.Controller.tick', tick), patch('radio.time.sleep'), \
                patch('radio.logging.basicConfig'), patch('radio.BoundedFileHandler'), \
                patch('radio.urlopen', side_effect=AssertionError('No network')), \
                patch('sys.stdout', new_callable=io.StringIO), \
                self.assertLogs('radio', level='ERROR'):
            main()
        self.assertEqual(played, ['music'])
        self.assertEqual(audio.level, 80)  # stale queued setting was not replayed
        audio.close.assert_called_once()
        index.close.assert_called_once()


class MQTTCompatibilityTests(unittest.TestCase):
    def mqtt(self, enabled):
        mqtt = MQTT.__new__(MQTT)
        mqtt.base, mqtt.uid = 'christmas/radio', 'christmas_radio'
        mqtt.scheduler_enabled = enabled
        mqtt.client = Mock()
        mqtt.commands = queue.Queue()
        return mqtt

    def test_existing_discovery_ids_topics_and_disabled_show_cleanup(self):
        mqtt = self.mqtt(True)
        mqtt.discover()
        configs = {call.args[0]: json.loads(call.args[1]) for call in mqtt.client.publish.call_args_list if call.args[1]}
        for component, key in [('sensor', k) for k in ('mode', 'track', 'category', 'music_count', 'advert_count', 'error')] + [('binary_sensor', 'xschedule'), ('switch', 'enabled'), ('switch', 'auto_shows'), ('number', 'volume'), ('button', 'play_show'), ('button', 'skip')]:
            self.assertIn(f'homeassistant/{component}/christmas_radio/{key}/config', configs)
        volume = configs['homeassistant/number/christmas_radio/volume/config']
        self.assertEqual(volume['unique_id'], 'christmas_radio_volume')
        self.assertEqual(volume['command_topic'], 'christmas/radio/set/volume')
        mqtt = self.mqtt(False)
        mqtt.discover()
        configs = {call.args[0]: call.args[1] for call in mqtt.client.publish.call_args_list}
        for component, key in [('binary_sensor', 'xschedule'), ('switch', 'auto_shows'), ('button', 'play_show')]:
            self.assertEqual(configs[f'homeassistant/{component}/christmas_radio/{key}/config'], '')
        self.assertTrue(configs['homeassistant/button/christmas_radio/skip/config'])

    def test_retained_commands_ignored_and_current_commands_queued(self):
        mqtt = self.mqtt(True)
        message = Mock(topic='christmas/radio/command', payload=b'play_show', retain=True)
        mqtt.on_message(None, None, message)
        self.assertTrue(mqtt.commands.empty())
        message.retain = False
        mqtt.on_message(None, None, message)
        self.assertEqual(mqtt.commands.get_nowait()[:2], ('play_show', None))

    def test_stop_survives_rate_limit_and_full_command_queue(self):
        mqtt = self.mqtt(False)
        mqtt.tokens = 0
        mqtt.token_at = __import__('time').monotonic()
        from radio import CommandQueue
        mqtt.commands = CommandQueue(maxsize=2)
        mqtt.commands.put_nowait(('start', None))
        mqtt.commands.put_nowait(('skip', None))
        mqtt.on_message(None, None, Mock(topic='christmas/radio/command',
                                        payload=b'stop', retain=False))
        self.assertEqual([mqtt.commands.get_nowait()[0] for _ in range(2)],
                         ['stop', 'skip'])
        mqtt.commands.put_nowait(('settings', {'enabled': True}))
        mqtt.commands.put_nowait(('enabled', True))
        mqtt.on_message(None, None, Mock(topic='christmas/radio/set/enabled',
                                        payload=b'OFF', retain=False))
        self.assertEqual(mqtt.commands.get_nowait(), ('stop', None))
        self.assertTrue(mqtt.commands.empty())


if __name__ == '__main__':
    unittest.main()
