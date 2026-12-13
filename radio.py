"""Christmas Radio v0.1.2 — single-owner playback coordinator."""
import argparse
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

ROOT = Path(__file__).resolve().parent
LOG = logging.getLogger('radio')
EXTENSIONS = {'.mp3', '.wav', '.flac', '.ogg', '.m4a', '.aac', '.wma', '.opus'}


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


class Watchdog:
    # Independent of the controller and logging locks; capture all threads on a hang.
    def __init__(self, path, timeout=60):
        self.path, self.timeout = path, timeout
        self.last = time.monotonic()
        self.stop = threading.Event()
        threading.Thread(target=self.run, daemon=True, name='radio-watchdog').start()

    def beat(self):
        self.last = time.monotonic()

    def run(self):
        while not self.stop.wait(2):
            if time.monotonic() - self.last >= self.timeout:
                try:
                    with open(self.path, 'a', encoding='utf-8') as f:
                        f.write('\n' + time.strftime('%Y-%m-%d %H:%M:%S') + ' Main loop stalled; restarting (exit 75).\n')
                        f.flush()
                        faulthandler.dump_traceback(file=f, all_threads=True)
                finally:
                    os._exit(75)


def scan(folder):
    return sorted(p for p in Path(folder).rglob('*') if p.is_file() and p.suffix.lower() in EXTENSIONS)


class Rotation:
    def __init__(self, config):
        self.config = config
        self.kind = 'music'
        self.remaining = 0
        self.used = {'music': set(), 'advert': set()}
        self.last = {'music': None, 'advert': None}
        self.counts = {'music': 0, 'advert': 0}

    def next(self):
        libraries = {k: scan(self.config[k + '_folder']) for k in self.used}
        self.counts = {k: len(v) for k, v in libraries.items()}
        for _ in range(2):
            k = self.kind
            if self.remaining <= 0:
                self.remaining = random.randint(*self.config[k + '_per_cycle'])
            files = libraries[k]
            if files:
                self.used[k].intersection_update(files)
                candidates = [p for p in files if p not in self.used[k]]
                if not candidates:
                    self.used[k].clear()
                    candidates = files[:]
                if len(candidates) > 1 and self.last[k] in candidates:
                    candidates.remove(self.last[k])
                chosen = random.choice(candidates)
                self.used[k].add(chosen)
                self.last[k] = chosen
                self.remaining -= 1
                if self.remaining == 0:
                    self.kind = 'advert' if k == 'music' else 'music'
                return k, chosen
            self.remaining = 0
            self.kind = 'advert' if k == 'music' else 'music'
        return None


class Scheduler:
    def __init__(self, config):
        self.base = config['url'].rstrip('/')
        self.playlist = config['playlist']
        self.timeout = config.get('timeout_seconds', 1.5)
        self.last = None

    def request(self, endpoint, params):
        url = self.base + '/' + endpoint + '?' + urlencode(params, quote_via=quote)
        with urlopen(url, timeout=self.timeout) as response:
            data = json.load(response)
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
    def select(self): return {'name': 'Simulated 10-second show', 'id': '1'}
    def start(self, step): self.until = time.monotonic() + 10


class Audio:
    def __init__(self, cfg):
        import vlc
        self.vlc = vlc
        self.instance = vlc.Instance('--no-video', '--quiet')
        if not self.instance:
            raise RuntimeError('Could not create LibVLC instance')
        self.player = self.instance.media_player_new()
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
        self.media = self.instance.media_new_path(str(path.resolve()))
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
        s = self.player.get_state()
        if s in (self.vlc.State.Ended, self.vlc.State.Error):
            if s == self.vlc.State.Error:
                LOG.warning('VLC playback error; skipping file')
            return True
        now = time.monotonic()
        if now - self.started > 8 and s in (self.vlc.State.NothingSpecial, self.vlc.State.Opening, self.vlc.State.Stopped):
            LOG.warning('VLC failed to start or stopped unexpectedly')
            return True
        # Playing, buffering or paused is not evidence of forward progress.
        if now >= self.progress_check_at:
            self.progress_check_at = now + 1
            position = self.player.get_time()
            if position >= 0 and position != self.last_position:
                self.last_position = position
                self.progress_at = now
        if now - self.progress_at >= 20:
            LOG.warning('VLC playback stalled for 20 seconds (state=%s, position=%s ms); skipping file', s, self.last_position)
            return True
        return False

    def position(self):
        return max(0, self.player.get_time()), max(0, self.player.get_length())

    def close(self):
        self.stop()
        self.player.release()
        self.instance.release()


class Controller:
    def __init__(self, cfg, audio, scheduler, clock=time.monotonic):
        self.cfg, self.audio, self.scheduler, self.clock = cfg, audio, scheduler, clock
        self.rotation = Rotation(cfg)
        self.enabled = cfg.get('auto_start', False)
        self.auto_shows = True
        self.volume = cfg['volume']
        self.kind = None
        self.track = None
        self.pending = False
        self.fade_started = None
        self.show_hold_until = 0
        self.cooldown_until = 0
        self.busy = False
        self.online = False
        self.status = {}
        self.poll_at = 0
        self.retry_at = 0
        self.error = ''
        self.mode = 'stopped'
        self.idle_reads = 0

    def stop_audio(self):
        if self.track is not None:
            self.audio.stop()
        self.kind = self.track = self.fade_started = None

    def command(self, cmd, value=None):
        if cmd == 'start': self.enabled = True
        elif cmd == 'stop':
            self.enabled = False
            self.pending = False
            self.stop_audio()
        elif cmd == 'skip':
            if self.track: self.stop_audio()
        elif cmd == 'volume':
            try: self.volume = max(0, min(100, int(value)))
            except (TypeError, ValueError): return
            self.audio.volume = self.volume
            if self.fade_started is None: self.audio.set_volume(self.volume)
        elif cmd == 'auto_shows':
            self.auto_shows = str(value).upper() == 'ON'
        elif cmd in ('play_show', 'viewer_show'):
            if cmd == 'viewer_show' and not self.auto_shows: return
            if not self.enabled or self.pending or self.busy or not self.online or self.status.get('status') != 'idle': return
            if cmd == 'viewer_show' and self.clock() < self.cooldown_until: return
            self.pending = True
            LOG.info('Show requested (%s)', cmd)

    def poll(self, now):
        if now < self.poll_at: return
        self.poll_at = now + self.cfg['poll_seconds']
        try:
            self.status = self.scheduler.status()
            self.online = True
            self.idle_reads = self.idle_reads + 1 if self.status['status'] == 'idle' else 0
            if self.status['status'] != 'idle':
                if not self.busy: LOG.info('xSchedule playing: %s', self.status.get('step'))
                self.busy = True
                self.show_hold_until = 0
                self.pending = False
            elif self.busy and now >= self.show_hold_until and self.idle_reads >= 2:
                self.busy = False
                self.cooldown_until = now + self.cfg['show_cooldown_seconds']
                LOG.info('xSchedule idle; radio can resume')
        except Exception as exc:
            if self.online or not self.error: LOG.warning('xSchedule status unavailable: %s', exc)
            self.online = False
            self.idle_reads = 0
            self.error = str(exc)

    def start_show(self, now):
        self.pending = False
        try:
            step = self.scheduler.select()
        except Exception as exc:
            self.error = str(exc)
            LOG.warning('Unable to select show: %s', exc)
            return
        # A command timeout is ambiguous: hold radio until status proves idle.
        self.busy = True
        self.idle_reads = 0
        self.show_hold_until = now + 8
        try:
            self.scheduler.start(step)
            self.error = ''
            LOG.info('Requested sequence: %s', step['name'])
        except Exception as exc:
            self.error = str(exc)
            LOG.warning('Show command uncertain or failed: %s', exc)
        self.show_hold_until = self.clock() + 8
        self.poll_at = 0

    def tick(self):
        now = self.clock()
        self.poll(now)
        if self.busy or not self.online:
            self.stop_audio()
            self.pending = False
            self.mode = 'show' if self.online and self.status.get('status') != 'idle' else 'waiting_for_xschedule'
            return
        if not self.enabled:
            self.stop_audio()
            self.mode = 'stopped'
            return
        if self.track is not None:
            self.audio.sync_volume()
        if self.track is not None and self.audio.finished():
            self.stop_audio()
            self.retry_at = now + 0.2
        if self.pending:
            if self.track is not None and self.kind == 'advert' and self.cfg['finish_advert']:
                self.mode = 'show_queued'
                return
            if self.track is not None:
                if self.fade_started is None: self.fade_started = now
                duration = self.cfg['fade_seconds']
                fraction = min(1, (now - self.fade_started) / duration) if duration else 1
                self.audio.set_volume(round(self.volume * (1 - fraction)))
                self.mode = 'fading'
                if fraction < 1: return
                self.stop_audio()
            self.start_show(now)
            self.mode = 'waiting_for_xschedule' if self.busy else 'radio_idle'
            return
        if self.track is None and now >= self.retry_at:
            try:
                selection = self.rotation.next()
                if selection is None:
                    self.error = 'No audio files in either folder'
                    self.retry_at = now + 5
                    self.mode = 'radio_idle'
                    return
                self.kind, self.track = selection
                self.audio.volume = self.volume
                self.audio.play(self.track)
                self.error = ''
                LOG.info('Playing %s: %s', self.kind, self.track.name)
            except Exception as exc:
                self.error = str(exc)
                LOG.warning('Audio selection/playback failed: %s', exc)
                self.stop_audio()
                self.retry_at = now + 2
        self.mode = self.kind or 'radio_idle'

    def snapshot(self):
        pos, length = self.audio.position() if self.track else (0, 0)
        return {'mode': self.mode, 'enabled': 'ON' if self.enabled else 'OFF',
                'auto_shows': 'ON' if self.auto_shows else 'OFF', 'volume': self.volume,
                'track': self.status.get('step', '') if self.mode == 'show' else (self.track.name if self.track else ''),
                'category': self.kind or ('show' if self.mode == 'show' else ''),
                'position_ms': self.status.get('positionms', 0) if self.mode == 'show' else pos,
                'duration_ms': self.status.get('lengthms', 0) if self.mode == 'show' else length,
                'xschedule': 'ON' if self.online else 'OFF', 'music_count': self.rotation.counts['music'],
                'advert_count': self.rotation.counts['advert'], 'error': self.error}


class MQTT:
    def __init__(self, cfg, commands):
        import paho.mqtt.client as mqtt
        self.cfg, self.commands = cfg, commands
        self.base = cfg.get('topic', 'christmas/radio').rstrip('/')
        self.uid = cfg.get('device_id', 'christmas_radio')
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=self.uid)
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
        client.subscribe('homeassistant/status')
        self.discover()
        client.publish(self.base + '/availability', 'online', qos=1, retain=True)
        LOG.info('MQTT connected')

    def on_message(self, client, userdata, msg):
        try: value = msg.payload.decode().strip()
        except UnicodeError: return
        if msg.topic == 'homeassistant/status':
            if value == 'online': self.discover()
            return
        if msg.retain: return  # never execute old retained commands
        if msg.topic == self.base + '/command':
            if value in ('start', 'stop', 'skip', 'play_show', 'viewer_show'): self.commands.put((value, None, time.monotonic()))
        else:
            cmd = msg.topic.rsplit('/', 1)[-1]
            if cmd == 'enabled' and value in ('ON', 'OFF'): self.commands.put(('start' if value == 'ON' else 'stop', None, time.monotonic()))
            elif cmd in ('volume', 'auto_shows'): self.commands.put((cmd, value, time.monotonic()))

    def discover(self):
        common = {'availability_topic': self.base + '/availability', 'device': {'identifiers': [self.uid], 'name': 'Christmas Radio', 'manufacturer': 'Kairix', 'model': 'Radio Controller', 'sw_version': '0.1.2'}}
        def entity(component, key, name, **fields):
            payload = dict(common, name=name, unique_id=self.uid + '_' + key, **fields)
            self.client.publish(f'homeassistant/{component}/{self.uid}/{key}/config', json.dumps(payload), qos=1, retain=True)
        def state(key): return {'state_topic': self.base + '/state', 'value_template': '{{ value_json.' + key + ' }}'}
        for key, name in [('mode','Playback mode'), ('track','Now playing'), ('category','Track category'), ('music_count','Music tracks'), ('advert_count','Advertisements'), ('error','Last error')]:
            entity('sensor', key, name, **state(key))
        entity('binary_sensor', 'xschedule', 'xSchedule connection', **state('xschedule'), device_class='connectivity')
        for key, name in [('enabled','Radio'), ('auto_shows','Automatic shows')]:
            entity('switch', key, name, **state(key), command_topic=self.base + '/set/' + key)
        entity('number', 'volume', 'Radio volume', **state('volume'), command_topic=self.base + '/set/volume', min=0, max=100, step=1, mode='slider', unit_of_measurement='%')
        for key, name in [('play_show','Play random show'), ('skip','Skip radio track')]:
            entity('button', key, name, command_topic=self.base + '/command', payload_press=key)

    def publish(self, snapshot):
        if self.client.is_connected(): self.client.publish(self.base + '/state', json.dumps(snapshot), qos=0, retain=True)

    def close(self):
        if self.client.is_connected():
            self.client.publish(self.base + '/availability', 'offline', qos=1, retain=True).wait_for_publish(timeout=2)
        self.client.disconnect()
        self.client.loop_stop()


def load_config(path):
    cfg = json.loads(Path(path).read_text(encoding='utf-8-sig'))
    for k in ('music_folder', 'advert_folder'):
        p = Path(os.path.expandvars(cfg[k])).expanduser()
        if not p.is_absolute(): p = Path(path).resolve().parent / p
        cfg[k] = p
    for k in ('music_per_cycle','advert_per_cycle'):
        a,b = cfg[k]
        if not (isinstance(a,int) and isinstance(b,int) and 1 <= a <= b <= 100): raise ValueError(k + ' must be [min,max] with 1 <= min <= max <= 100')
    if not 0 <= cfg['volume'] <= 100 or cfg['fade_seconds'] < 0 or cfg['poll_seconds'] <= 0 or cfg['show_cooldown_seconds'] < 0:
        raise ValueError('Invalid volume or timing settings')
    return cfg


def console(commands):
    for line in sys.stdin:
        parts = line.strip().split(maxsplit=1)
        if parts: commands.put((parts[0].lower(), parts[1] if len(parts)>1 else None))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', default=str(ROOT/'config.json'))
    parser.add_argument('--check', action='store_true', help='Read-only folder and xSchedule checks')
    parser.add_argument('--simulate', action='store_true', help='Real radio audio, fake 10-second shows, no MQTT')
    parser.add_argument('--recover', action='store_true', help='Restore runtime settings after watchdog restart')
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s', handlers=[logging.StreamHandler(), RotatingFileHandler(ROOT/'radio.log', maxBytes=2_000_000, backupCount=3, encoding='utf-8')])
    disable_quickedit()
    cfg = load_config(args.config)
    scheduler = SimScheduler() if args.simulate else Scheduler(cfg['xschedule'])
    if args.check and args.simulate:
        parser.error('--check and --simulate are separate modes')
    if args.check:
        for key in ('music_folder','advert_folder'):
            print(f'{key}: {cfg[key]} — {len(scan(cfg[key]))} supported audio files; exists={cfg[key].is_dir()}')
        print('Status:', json.dumps(scheduler.status(), indent=2))
        print('Playlists:', json.dumps(scheduler.playlists(), indent=2))
        print('Eligible show steps:', json.dumps(scheduler.steps(), indent=2))
        return
    commands = queue.Queue()
    audio = Audio(cfg)
    controller = Controller(cfg, audio, scheduler)
    recovery_file = Path(args.config).resolve().with_name('radio-recovery.json')
    if args.recover and not args.simulate:
        try:
            restored = json.loads(recovery_file.read_text(encoding='utf-8'))
            controller.enabled = restored['enabled'] is True
            controller.auto_shows = restored['auto_shows'] is True
            controller.command('volume', restored['volume'])
            LOG.info('Restored radio settings after watchdog restart')
        except Exception:
            LOG.exception('Could not restore radio settings; using configuration defaults')
    saved_settings = None
    watchdog = Watchdog(ROOT/'watchdog.log')
    mqtt = None
    try:
        if cfg['mqtt']['enabled'] and not args.simulate: mqtt = MQTT(cfg['mqtt'], commands)
        threading.Thread(target=console, args=(commands,), daemon=True).start()
        print('Commands: start | stop | skip | play_show | viewer_show | volume 70 | status | quit')
        if args.simulate: print('SIMULATION: no real xSchedule commands or MQTT; audio is real.')
        last_publish = 0
        while True:
            watchdog.beat()
            # Bound work per iteration so command bursts cannot starve playback.
            for _ in range(100):
                try: item = commands.get_nowait()
                except queue.Empty: break
                cmd, val = item[:2]
                if len(item) == 3 and cmd in ('skip', 'play_show', 'viewer_show') and time.monotonic() - item[2] > 15:
                    LOG.warning('Discarding stale MQTT command: %s', cmd)
                    continue
                if cmd == 'quit': return
                if cmd == 'status': print(json.dumps(controller.snapshot(), indent=2))
                else: controller.command(cmd, val)
            settings = {'enabled': controller.enabled, 'auto_shows': controller.auto_shows, 'volume': controller.volume}
            if not args.simulate and settings != saved_settings:
                try:
                    tmp = recovery_file.with_suffix('.tmp')
                    tmp.write_text(json.dumps(settings), encoding='utf-8')
                    os.replace(tmp, recovery_file)
                    saved_settings = settings
                except OSError:
                    LOG.exception('Unable to save recovery settings')
                    saved_settings = settings
            controller.tick()
            if time.monotonic() - last_publish >= 1:
                if mqtt: mqtt.publish(controller.snapshot())
                last_publish = time.monotonic()
            time.sleep(0.05)
    except KeyboardInterrupt:
        pass
    except Exception:
        LOG.exception('Radio controller failed')
        raise SystemExit(75)
    finally:
        try:
            audio.close()
            if mqtt: mqtt.close()
        finally:
            watchdog.stop.set()


if __name__ == '__main__':
    main()
