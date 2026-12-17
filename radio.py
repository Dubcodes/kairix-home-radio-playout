"""Kairix Home Radio Playout v0.2.0-beta.1 — single-owner playback coordinator."""
import argparse
from contextlib import ExitStack
import faulthandler
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import queue
import random
import sys
import threading
import time
from urllib.parse import urlencode, quote
from urllib.request import urlopen
from configuration import FOLDERS, load_config
from library import EXTENSIONS, LibraryIndex, roots, scan, scan_folders
from rotation import Rotation
from coordinator import Controller
from operational import SCHEMA, Settings, parse_command
from playout import RequiredSchedule
from analysis_service import AnalysisService
from playback_history import PlaybackHistory, export_database
from persistence import PeriodicWriter

ROOT = Path(__file__).resolve().parent
LOG = logging.getLogger('radio')


def disable_quickedit():
    # Classic Windows console selection can block synchronous console writes.
    if os.name != 'nt':
        return
    try:
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.GetStdHandle.argtypes = [wintypes.DWORD]
        kernel.GetStdHandle.restype = wintypes.HANDLE
        kernel.GetConsoleMode.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        kernel.SetConsoleMode.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        handle = kernel.GetStdHandle(-10 & 0xffffffff)
        mode = wintypes.DWORD()
        if kernel.GetConsoleMode(handle, ctypes.byref(mode)):
            if not kernel.SetConsoleMode(handle, (mode.value | 0x80) & ~0x40):
                LOG.warning('Could not disable console QuickEdit')
    except Exception:
        LOG.exception('Could not disable console QuickEdit')


class BoundedFileHandler(RotatingFileHandler):
    """Treat zero backups as truncation, rather than unbounded append."""

    def doRollover(self):
        if self.backupCount:
            return super().doRollover()
        if self.stream:
            self.stream.close()
        self.stream = None
        with open(self.baseFilename, 'w', encoding=self.encoding):
            pass
        if not self.delay:
            self.stream = self._open()


class Watchdog:
    # Independent of the controller and logging locks; capture all threads on a hang.
    def __init__(self, path, timeout=60, before_exit=None,
                 max_bytes=5_000_000, backups=5):
        self.path, self.timeout = path, timeout
        self.before_exit = before_exit
        self.max_bytes, self.backups = max_bytes, backups
        self.last = time.monotonic()
        self.stop = threading.Event()
        threading.Thread(target=self.run, daemon=True, name='radio-watchdog').start()

    def beat(self):
        self.last = time.monotonic()

    def run(self):
        while not self.stop.wait(2):
            if time.monotonic() - self.last >= self.timeout:
                # A wedged filesystem must not disable the watchdog.
                guard = threading.Timer(4, os._exit, args=(75,))
                guard.daemon = True
                guard.start()
                if self.before_exit is not None:
                    try: self.before_exit()
                    except Exception: pass
                try:
                    self.rotate()
                    with open(self.path, 'a', encoding='utf-8') as f:
                        f.write('\n' + time.strftime('%Y-%m-%d %H:%M:%S') + ' Main loop stalled; restarting (exit 75).\n')
                        f.flush()
                        faulthandler.dump_traceback(file=f, all_threads=True)
                finally:
                    os._exit(75)

    def rotate(self):
        path = Path(self.path)
        if not path.exists() or path.stat().st_size < self.max_bytes: return
        if self.backups == 0:
            path.unlink()
            return
        for number in range(self.backups, 0, -1):
            target = path.with_name(path.name + f'.{number}')
            source = path if number == 1 else path.with_name(path.name + f'.{number - 1}')
            if source.exists():
                target.unlink(missing_ok=True)
                source.replace(target)


class Scheduler:
    def __init__(self, config):
        self.base = config['url'].rstrip('/')
        self.playlist = config['playlist']
        self.timeout = config.get('timeout_seconds', 1.5)
        self.last = None

    def request(self, endpoint, params):
        url = self.base + '/' + endpoint + '?' + urlencode(params, quote_via=quote)
        deadline = time.monotonic() + self.timeout
        with urlopen(url, timeout=self.timeout) as response:
            chunks, size = [], 0
            while True:
                if time.monotonic() >= deadline:
                    raise TimeoutError('xSchedule response deadline exceeded')
                chunk = response.read(8192)
                if not chunk: break
                size += len(chunk)
                if size > 1_048_576:
                    raise ValueError('xSchedule response exceeds 1 MiB')
                chunks.append(chunk)
            data = json.loads(b''.join(chunks))
        if not isinstance(data, dict):
            raise RuntimeError('Unexpected xSchedule response')
        data = {str(k).lower(): v for k, v in data.items()}
        if str(data.get('result', '')).lower() in ('failed', 'failure', 'error', 'false'):
            raise RuntimeError(str(data.get('message', data)))
        return data

    def status(self):
        data = self.request('xScheduleQuery', {'Query': 'GetPlayingStatus', 'Parameters': ''})
        data['status'] = str(data.get('status', '')).lower()
        if data['status'] not in ('idle', 'playing', 'paused'):
            raise RuntimeError('Unrecognised playback status: ' + str(data))
        return data

    def playlists(self):
        return self.request('xScheduleQuery', {'Query': 'GetPlayLists', 'Parameters': ''})['playlists']

    def steps(self):
        data = self.request('xScheduleQuery', {'Query': 'GetPlayListSteps', 'Parameters': self.playlist})
        return [s for s in data['steps'] if s.get('name') and not any(str(s.get(k, '')).lower() == 'true' for k in ('everystep', 'startonly', 'endonly'))]

    def select(self):
        steps = self.steps()
        if not steps:
            raise RuntimeError('No eligible steps in playlist ' + self.playlist)
        options = [s for s in steps if s['name'] != self.last] or steps
        return random.choice(options)

    def refresh(self, step):
        matches = [s for s in self.steps() if s['name'] == step['name']]
        exact = [s for s in matches if str(s.get('id')) == str(step.get('id'))]
        choices = exact or matches
        if len(choices) != 1 or choices[0].get('id') is None:
            raise RuntimeError('Selected sequence missing or ambiguous')
        return choices[0]

    def start(self, step):
        # IDs are read fresh; using them avoids comma-delimited name problems.
        playlist = next((p for p in self.playlists() if p['name'].casefold() == self.playlist.casefold()), None)
        if playlist is None:
            raise RuntimeError('Playlist missing: ' + self.playlist)
        if self.status()['status'] != 'idle':
            raise RuntimeError('xSchedule is already playing')
        result = self.request('xScheduleCommand', {'Command': 'Play specified playlist step once only', 'Parameters': f"id:{playlist['id']},id:{step['id']}"})
        self.last = step['name']
        LOG.info('xSchedule command response: %s', result)


class SimScheduler:
    """No network requests; simulates a 10-second show for radio handover tests."""
    playlist = 'Simulated show'
    def __init__(self): self.until = 0
    def status(self):
        return {'status': 'playing', 'step': 'Simulated 10-second show'} if time.monotonic() < self.until else {'status': 'idle'}
    def select(self): return {'name': 'Simulated 10-second show', 'id': '1', 'duration_seconds': 10}
    def start(self, step): self.until = time.monotonic() + 10


class Audio:
    def __init__(self, cfg):
        import vlc
        self.vlc = vlc
        self.instance = vlc.Instance('--no-video', '--quiet')
        if not self.instance:
            raise RuntimeError('Could not create LibVLC instance')
        try:
            self.player = self.instance.media_player_new()
            if not self.player:
                raise RuntimeError('Could not create LibVLC media player')
        except BaseException:
            self.instance.release()
            raise
        self.media = None
        self.device = cfg.get('audio_device_id', '')
        self.started = 0
        self.volume = cfg['volume']
        self.target_volume = self.volume
        self.volume_check_at = 0
        self.progress_at = 0
        self.progress_check_at = 0
        self.last_position = -1

    def play(self, path):
        self.stop()
        self.heard_audio = False
        self.heard_muted = False
        # The library scanner supplied this canonical path off the playback thread.
        self.media = self.instance.media_new_path(str(path))
        self.player.set_media(self.media)
        if self.device:
            self.player.audio_output_device_set(None, self.device)
        self.set_volume(self.volume)
        self.started = time.monotonic()
        self.progress_at = self.started
        self.progress_check_at = 0
        self.last_position = -1
        if self.player.play() == -1:
            self.stop()
            raise RuntimeError('VLC could not start ' + str(path))
        self.set_volume(self.volume)

    def set_volume(self, value):
        # Keep the current fade level separate from the normal radio volume.
        self.target_volume = int(value)
        self.player.audio_set_volume(self.target_volume)
        self.volume_check_at = 0

    def sync_volume(self):
        # LibVLC can create its Windows audio output asynchronously after play().
        # Reconcile the current requested level once output is active, and retry
        # if the audio output is recreated or the initial write was ignored.
        if self.media is None:
            return
        now = time.monotonic()
        if now < self.volume_check_at:
            return
        self.volume_check_at = now + 0.25
        if self.player.get_state() != self.vlc.State.Playing:
            return
        actual = self.player.audio_get_volume()
        if actual != self.target_volume:
            self.player.audio_set_volume(self.target_volume)
        if self.target_volume > 0 and self.player.audio_get_mute() == 1:
            self.player.audio_set_mute(False)

    def stop(self):
        self.player.stop()
        self.player.set_media(None)
        if self.media is not None:
            self.media.release()
            self.media = None

    def finished(self):
        return self.outcome() is not None

    def audible(self):
        if self.player.get_state() == self.vlc.State.Playing:
            audible = self.player.audio_get_volume() > 0 and self.player.audio_get_mute() != 1
            self.heard_muted = (getattr(self, 'heard_muted', False) or
                                (not audible and not getattr(self, 'intentional_fade', False)))
            self.heard_audio = getattr(self, 'heard_audio', False) or audible
            return audible
        return True

    def outcome(self):
        """Completion is distinct from VLC errors, startup failures and stalls."""
        s = self.player.get_state()
        if s in (self.vlc.State.Ended, self.vlc.State.Error):
            if s == self.vlc.State.Error:
                LOG.warning('VLC playback error; skipping file')
            return ('complete' if s == self.vlc.State.Ended and getattr(self, 'heard_audio', False)
                    and not getattr(self, 'heard_muted', False) else 'failed')
        now = time.monotonic()
        if now - self.started > 8 and s in (self.vlc.State.NothingSpecial, self.vlc.State.Opening, self.vlc.State.Stopped):
            LOG.warning('VLC failed to start or stopped unexpectedly')
            return 'failed'
        # Playing, buffering or paused is not evidence of forward progress.
        if now >= self.progress_check_at:
            self.progress_check_at = now + 1
            position = self.player.get_time()
            if position >= 0 and position != self.last_position:
                self.last_position = position
                self.progress_at = now
        if now - self.progress_at >= 20:
            LOG.warning('VLC playback stalled for 20 seconds (state=%s, position=%s ms); skipping file', s, self.last_position)
            return 'failed'
        return None

    def position(self):
        return max(0, self.player.get_time()), max(0, self.player.get_length())

    def close(self):
        self.stop()
        self.player.release()
        self.instance.release()


class CommandQueue(queue.Queue):
    """A Stop invalidates older playback requests, even at capacity."""
    def put_nowait(self, item):
        if item[0] != 'stop' and item[:2] != ('enabled', False):
            return super().put_nowait(item)
        with self.not_full:
            keep = [cmd for cmd in self.queue if cmd[0] not in
                    ('stop', 'start', 'enabled', 'reset_settings', 'settings')]
            if self.maxsize and len(keep) >= self.maxsize:
                keep.pop()
            self.unfinished_tasks += 1 + len(keep) - len(self.queue)
            self.queue.clear()
            self.queue.append(('stop', None))
            self.queue.extend(keep)
            self.not_empty.notify()


class MQTT:
    def __init__(self, cfg, commands, scheduler_enabled=True):
        import paho.mqtt.client as mqtt
        self.cfg, self.commands = cfg, commands
        self.scheduler_enabled = scheduler_enabled
        self.base = cfg.get('topic', 'christmas/radio').rstrip('/')
        self.uid = cfg.get('device_id', 'christmas_radio')
        self.tokens = 40.0
        self.token_at = time.monotonic()
        self.last_snapshot = None
        self.last_publish = 0
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=self.uid)
        self.client.max_queued_messages_set(256)
        if cfg.get('username'): self.client.username_pw_set(cfg['username'], cfg.get('password', ''))
        if cfg.get('tls'): self.client.tls_set()
        self.client.will_set(self.base + '/availability', 'offline', qos=1, retain=True)
        self.client.on_connect = self.on_connect
        self.client.on_message = self.on_message
        self.client.reconnect_delay_set(1, 30)
        self.client.connect_async(cfg['host'], cfg.get('port', 1883), 30)
        self.client.loop_start()

    def on_connect(self, client, userdata, flags, reason_code, properties):
        if reason_code.is_failure:
            LOG.warning('MQTT connection refused: %s', reason_code); return
        client.subscribe(self.base + '/command', qos=1)
        client.subscribe(self.base + '/set/+', qos=1)
        self.rediscover_at = 0
        client.subscribe('homeassistant/status')
        self.discover()
        self.last_snapshot = None
        client.publish(self.base + '/availability', 'offline', qos=1, retain=True)
        LOG.info('MQTT connected')

    def on_message(self, client, userdata, msg):
        if len(msg.payload) > 8192: return
        try: value = msg.payload.decode().strip()
        except UnicodeError: return
        if msg.topic == 'homeassistant/status':
            if value == 'online' and time.monotonic() >= getattr(self, 'rediscover_at', 0):
                self.rediscover_at = time.monotonic() + 5
                self.discover()
            return
        if msg.retain: return  # never execute old retained commands
        now = time.monotonic()
        urgent_stop = ((msg.topic == self.base + '/command' and value == 'stop') or
                       (msg.topic == self.base + '/set/enabled' and value == 'OFF'))
        self.tokens = min(40, getattr(self, 'tokens', 40) + max(0, now - getattr(self, 'token_at', now)) * 20)
        self.token_at = now
        if not urgent_stop:
            if self.tokens < 1: return
            self.tokens -= 1
        command = None
        if msg.topic == self.base + '/command':
            if value in ('start', 'stop', 'skip', 'play_show', 'viewer_show', 'play_special', 'play_required', 'play_advert', 'reset_settings'):
                command = (value, None, now)
        elif msg.topic.startswith(self.base + '/set/'):
            cmd = msg.topic.rsplit('/', 1)[-1]
            if msg.topic != self.base + '/set/' + cmd: return
            try:
                if cmd == 'settings':
                    profile = json.loads(value)
                    if not isinstance(profile, dict) or set(profile) - SCHEMA.keys(): return
                    command = ('settings', profile, now)
                elif cmd in SCHEMA:
                    command = (cmd, parse_command(cmd, value), now)
            except (ValueError, TypeError, RecursionError):
                return
        if command:
            try: self.commands.put_nowait(command)
            except queue.Full:
                self.dropped = getattr(self, 'dropped', 0) + 1

    def discover(self):
        common = {'availability_topic': self.base + '/availability', 'device': {'identifiers': [self.uid], 'name': getattr(self, 'cfg', {}).get('station_name', 'Christmas Radio'), 'manufacturer': 'Kairix', 'model': 'Radio Controller', 'sw_version': '0.2.0-beta.1'}}
        def entity(component, key, name, **fields):
            payload = dict(common, name=name, unique_id=self.uid + '_' + key, **fields)
            self.client.publish(f'homeassistant/{component}/{self.uid}/{key}/config', json.dumps(payload), qos=1, retain=True)
        def state(key): return {'state_topic': self.base + '/state', 'value_template': '{{ value_json.' + key + ' }}'}
        for key, name in [('mode','Playback mode'), ('track','Now playing'), ('category','Track category'), ('music_count','Music tracks'), ('advert_count','Advertisements'), ('special_count', 'Specials'), ('required_count', 'Required playouts'), ('error','Last error'), ('settings_error', 'Settings persistence error'), ('required_error', 'Required playout error'), ('required_last_success_utc', 'Last completed required playout'), ('required_next_due_utc', 'Next required playout due')]:
            entity('sensor', key, name, **state(key))
        for key, name in [('title', 'Track title'), ('artist', 'Track artist')]:
            entity('sensor', key, name, **state(key))
        for key, name in [('analysis_available', 'Audio analysis available'),
                          ('uptime_seconds', 'Radio uptime seconds'),
                          ('library_last_scan_utc', 'Last library scan'),
                          ('last_successful_playback_utc', 'Last completed track')]:
            entity('sensor', key, name, **state(key), entity_category='diagnostic')
        if getattr(self, 'cfg', {}).get('publish_progress', False):
            for key, name in [('position_ms', 'Track position ms'),
                              ('duration_ms', 'Track duration ms'),
                              ('remaining_ms', 'Track remaining ms')]:
                entity('sensor', key, name, **state(key), entity_category='diagnostic')
        elif hasattr(self, 'cfg'):
            for key in ('position_ms', 'duration_ms', 'remaining_ms'):
                self.client.publish(f'homeassistant/sensor/{self.uid}/{key}/config', '', qos=1, retain=True)
        if self.scheduler_enabled:
            entity('binary_sensor', 'xschedule', 'xSchedule connection', **state('xschedule'), device_class='connectivity')
        else:
            for component, key in [('binary_sensor', 'xschedule'), ('switch', 'auto_shows'), ('button', 'play_show')]:
                self.client.publish(f'homeassistant/{component}/{self.uid}/{key}/config', '', qos=1, retain=True)
        show_settings = {'auto_shows', 'show_cooldown_seconds', 'return_fade_seconds', 'unknown_show_seconds', 'finish_advert'}
        for key, (default, low, high, name) in SCHEMA.items():
            if key == 'normalization_max_boost_db':
                self.client.publish(f'homeassistant/number/{self.uid}/{key}/config', '', qos=1, retain=True)
                continue
            if key in show_settings and not self.scheduler_enabled:
                if key not in ('auto_shows',):
                    component = 'switch' if low is None else 'number'
                    self.client.publish(f'homeassistant/{component}/{self.uid}/{key}/config', '', qos=1, retain=True)
                continue
            fields = dict(state(key), command_topic=self.base + '/set/' + key)
            if key not in ('enabled', 'volume'): fields['entity_category'] = 'config'
            if low is None:
                entity('switch', key, name, **fields)
            else:
                if key == 'volume' or key.endswith('_volume'): fields['unit_of_measurement'] = '%'
                entity('number', key, name, **fields, min=low, max=high, step=1 if type(default) is int else .1, mode='slider' if key == 'volume' else 'box')
        for key, name in [('required_due', 'Required playout due'), ('required_overdue', 'Required playout overdue')]:
            entity('binary_sensor', key, name, state_topic=self.base + '/state',
                   value_template="{{ 'ON' if value_json." + key + " else 'OFF' }}", entity_category='diagnostic')
        entity('binary_sensor', 'heartbeat', 'Playback loop health', **state('heartbeat'), expire_after=60, entity_category='diagnostic')
        for key, name in [('skip','Skip radio track'), ('play_advert','Play advertisement'), ('play_special','Play special'), ('play_required','Play required announcement')] + ([('play_show','Play random show')] if self.scheduler_enabled else []):
            entity('button', key, name, command_topic=self.base + '/command', payload_press=key)

    def publish(self, snapshot):
        if not self.client.is_connected(): return
        snapshot = dict(snapshot)
        if not self.cfg.get('publish_progress', False):
            snapshot.pop('position_ms', None)
            snapshot.pop('duration_ms', None)
            snapshot.pop('remaining_ms', None)
        if 'uptime_seconds' in snapshot:
            snapshot['uptime_seconds'] = 30 * (snapshot['uptime_seconds'] // 30)
        now = time.monotonic()
        if snapshot != self.last_snapshot or now - self.last_publish >= 30:
            self.client.publish(self.base + '/state', json.dumps(dict(snapshot, heartbeat='ON')), qos=0, retain=True)
            self.client.publish(self.base + '/availability', 'online', qos=1, retain=True)
            self.last_snapshot, self.last_publish = snapshot, now

    def close(self):
        if self.client.is_connected():
            self.client.publish(self.base + '/availability', 'offline', qos=1, retain=True).wait_for_publish(timeout=2)
        self.client.disconnect()
        self.client.loop_stop()


def console(commands):
    for line in sys.stdin:
        parts = line.strip().split(maxsplit=1)
        if parts:
            try: commands.put_nowait((parts[0].lower(), parts[1] if len(parts)>1 else None))
            except queue.Full: LOG.warning('Command queue full; console command rejected')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', default=str(ROOT/'config.json'))
    parser.add_argument('--check', action='store_true', help='Read-only folder and xSchedule checks')
    parser.add_argument('--simulate', action='store_true', help='Real radio audio, fake 10-second shows, no MQTT')
    parser.add_argument('--recover', action='store_true', help='Restore runtime settings after watchdog restart')
    parser.add_argument('--export-history', metavar='CSV',
                        help='Export recorded history to CSV without starting playback')
    args = parser.parse_args()
    if args.export_history:
        export_database(Path(args.config).resolve().parent/'Data/history.sqlite',
                        args.export_history)
        return
    if args.check and args.simulate:
        parser.error('--check and --simulate are separate modes')
    try:
        cfg = load_config(args.config, migrate=not (args.check or args.simulate), create_folders=not args.check)
    except (ValueError, OSError, TypeError) as exc:
        parser.error(f'Check config.json and directory permissions ({exc})')
    scheduler = SimScheduler() if args.simulate else (Scheduler(cfg['xschedule']) if cfg['xschedule']['enabled'] else None)
    if args.check:
        for kind in FOLDERS:
            result = scan_folders(cfg[kind + '_folders'], recursive=cfg['recursive_scan'], max_entries=cfg['library_max_entries'], seconds=cfg['library_scan_seconds'])
            print(f'{kind}: {len(result.files)} supported audio files')
            for message in result.diagnostics: print(message)
        if scheduler is not None:
            print('Status:', json.dumps(scheduler.status(), indent=2))
            print('Playlists:', json.dumps(scheduler.playlists(), indent=2))
            print('Eligible show steps:', json.dumps(scheduler.steps(), indent=2))
        else:
            print('xSchedule disabled; no API requests made')
        return
    runtime_root = Path(args.config).resolve().parent
    log_name = 'radio-simulation.log' if args.simulate else 'radio.log'
    analysis = libraries = writer = None
    writable = True

    def cancel_children():
        if analysis: analysis.cancel.set()
        if libraries: libraries.cancel()

    def close_store(store):
        if writable: store.close()

    def save_settings():
        if writable: settings.flush(force=True)

    def stop_writer():
        nonlocal writable
        if writer:
            writable = writer.close()
            if not writable and analysis: analysis.cancel.set()

    stack = ExitStack()
    running = False
    try:
        watchdog = Watchdog(runtime_root/('watchdog-simulation.log' if args.simulate else 'watchdog.log'),
                            before_exit=cancel_children, max_bytes=cfg['watchdog_max_bytes'],
                            backups=cfg['watchdog_backups'])
        stack.callback(watchdog.stop.set)
        file_handler = BoundedFileHandler(runtime_root/log_name, maxBytes=cfg['log_max_bytes'], backupCount=cfg['log_backups'], encoding='utf-8')
        logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s', handlers=[logging.StreamHandler(), file_handler])
        stack.callback(file_handler.close)
        stack.callback(logging.getLogger().removeHandler, file_handler)
        disable_quickedit()
        commands = CommandQueue(maxsize=256)
        audio = Audio(cfg)
        stack.callback(audio.close)
        analysis = AnalysisService(cfg, runtime_root/'Data/analysis.sqlite') if cfg['analysis_enabled'] and not args.simulate else None
        if analysis: stack.callback(close_store, analysis)
        libraries = LibraryIndex(cfg, isolated=True, analysis=analysis)
        stack.callback(libraries.close)
        # Simulation is memory-only and never imports production operational records.
        data = runtime_root / 'Data'
        settings = Settings(cfg, None if args.simulate else data/'settings.json',
                            legacy=None if args.simulate else runtime_root/'radio-recovery.json')
        required = RequiredSchedule(settings, None if args.simulate else data/'required.json')
        history = (PlaybackHistory(data/'history.sqlite',
                                   max_entries=cfg['history_max_entries'],
                                   retention_days=cfg['history_retention_days'],
                                   recent_limit=cfg['history_recent_limit'],
                                   max_bytes=cfg['history_max_bytes'])
                   if cfg['history_enabled'] and not args.simulate else None)
        if history: stack.callback(close_store, history)
        stack.callback(save_settings)
        controller = Controller(cfg, audio, scheduler, libraries=libraries, settings=settings,
                                required=required, analysis=analysis, history=history)
        writer = PeriodicWriter(settings, analysis, history) if not args.simulate else None
        stack.callback(stop_writer)
        stack.callback(controller.close, flush_settings=False)
        mqtt = None
        if cfg['mqtt']['enabled'] and not args.simulate:
            try:
                mqtt = MQTT(cfg['mqtt'], commands, scheduler_enabled=scheduler is not None)
                stack.callback(mqtt.close)
            except Exception:
                LOG.exception('MQTT unavailable; continuing local radio playback')
        threading.Thread(target=console, args=(commands,), daemon=True).start()
        show_commands = ' | play_show | viewer_show | auto_shows ON/OFF' if scheduler is not None else ''
        print('Commands: start | stop | skip' + show_commands + ' | play_advert | play_special | play_required | volume 70 | settings <JSON> | status | quit')
        if args.simulate: print('SIMULATION: no real xSchedule commands or MQTT; audio is real.')
        running = True
        last_publish = 0
        while True:
            watchdog.beat()
            # Bound work per iteration so command bursts cannot starve playback.
            for _ in range(100):
                try: item = commands.get_nowait()
                except queue.Empty: break
                cmd, val = item[:2]
                if len(item) == 3 and time.monotonic() - item[2] > 15:
                    LOG.warning('Discarding stale MQTT command: %s', cmd)
                    continue
                if cmd == 'quit': return
                if cmd == 'status': print(json.dumps(controller.snapshot(), indent=2))
                else: controller.command(cmd, val)
            controller.tick()
            if time.monotonic() - last_publish >= 1:
                if mqtt: mqtt.publish(controller.snapshot())
                last_publish = time.monotonic()
            time.sleep(0.05)
    except KeyboardInterrupt:
        pass
    except Exception as exc:
        if not running and not isinstance(exc, TimeoutError) and isinstance(exc, (ImportError, RuntimeError, OSError, ValueError)):
            LOG.exception('Startup failed. Check setup.bat, VLC architecture and writable storage')
            raise SystemExit(2)
        LOG.exception('Radio controller failed')
        raise SystemExit(75)
    finally:
        stack.close()


if __name__ == '__main__':
    main()
