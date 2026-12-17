"""Single playback owner: settings, category priority, fades and show handover."""
import json
import logging
import time

from operational import SCHEMA, Settings, parse_command
from playout import RequiredSchedule, show_duration, valid_duration
from rotation import Rotation
from audio_gain import effective_volume, track_gain_db

LOG = logging.getLogger('radio')


class Controller:
    def __init__(self, cfg, audio, scheduler, clock=time.monotonic, libraries=None,
                 settings=None, required=None, wall=time.time, analysis=None,
                 history=None):
        self.cfg, self.audio, self.scheduler, self.clock = cfg, audio, scheduler, clock
        self.settings = settings or Settings(cfg, clock=clock)
        self.analysis = analysis
        self.history = history
        self.wall = wall
        self.started_at = clock()
        self.last_successful_playback_utc = None
        self.required = required or RequiredSchedule(self.settings, clock=clock, wall=wall)
        self.rotation = Rotation(cfg, libraries, self.settings, history)
        self.kind = self.track = self.fade_started = None
        self.envelope = 1.0
        self.resume_fade = False
        self.pending = False
        self.show_step = None
        self.show_waited = False
        self.observed_show = None
        self.reserve_at = 0
        self.planning_warning = ''
        self.manual = set()
        self.show_hold_until = self.cooldown_until = 0
        self.busy = self.online = False
        self.status = {}
        self.poll_at = self.retry_at = 0
        self.special_at = clock() + self.values['special_interval_seconds']
        self.category_retry = {'advert': 0, 'special': 0}
        self.error = ''
        self.mode = 'stopped'
        self.idle_reads = 0
        self.required_intact = True
        self._last_level = None
        self.track_gain = 0.0
        if self.enabled:
            self.required.start()

    @property
    def values(self): return self.settings.values
    @property
    def enabled(self): return self.values['enabled']
    @enabled.setter
    def enabled(self, value): self.settings.update({'enabled': value})
    @property
    def auto_shows(self): return self.values['auto_shows']
    @auto_shows.setter
    def auto_shows(self, value): self.settings.update({'auto_shows': value})
    @property
    def volume(self): return self.values['volume']

    def level(self):
        return round(self.volume * self.values.get((self.kind or 'music') + '_volume', 100) / 100)

    def apply_volume(self):
        now = self.clock()
        envelope = 1.0
        if self.kind == 'music' and (self.attack or self.release):
            pos, length = self.audio.position()
            if self.attack:
                envelope = min(1, max(0, pos) / (1000 * self.attack))
            if self.release and length > 0:
                envelope = min(envelope, max(0, length - pos) / (1000 * self.release))
        if self.fade_started is not None:
            fraction = max(0, 1 - (now - self.fade_started) / self.fade_duration) if self.fade_duration else 0
            envelope = min(envelope, self.fade_origin * fraction, self.envelope)
        self.envelope = envelope
        level = effective_volume(self.volume,
                                 self.values.get((self.kind or 'music') + '_volume', 100),
                                 self.track_gain, envelope)
        if self.kind == 'required' and level <= 0:
            self.required_intact = False
        self.audio.volume = level
        self.audio.intentional_fade = self.kind == 'music' and envelope < 1 and self.level() > 0
        if level != self._last_level:
            self.audio.set_volume(level)
            self._last_level = level

    def stop_audio(self, result='interrupted'):
        if self.track is not None:
            if result == 'complete': self.last_successful_playback_utc = self.wall()
            if self.history: self.history.finish(result, result if result != 'complete' else '')
            if self.kind == 'required':
                if result == 'complete' and self.required_intact:
                    self.required.completed()
                    self.manual.discard('required')
                else:
                    self.required.fail('Required playout ' + (result if result != 'complete' else 'muted or incomplete'))
            if self.kind == 'special':
                self.special_at = self.clock() + self.values['special_interval_seconds']
            self.audio.stop()
        self.kind = self.track = self.fade_started = None
        self.track_gain = 0.0

    def apply_settings(self, changes):
        old = dict(self.values)
        self.settings.update(changes)
        if self.enabled and (not old['enabled'] or (not old['required_enabled'] and self.values['required_enabled'])):
            self.required.start()
        if not self.enabled:
            self.pending = False
            self.manual.clear()
            self.stop_audio()
        if old['special_interval_seconds'] != self.values['special_interval_seconds'] or old['special_enabled'] != self.values['special_enabled']:
            self.special_at = self.clock() + self.values['special_interval_seconds']
        for kind in ('special', 'required', 'advert'):
            if not self.values[kind + '_enabled']:
                self.manual.discard(kind)
        self.apply_volume()
        self.retry_at = 0

    def command(self, cmd, value=None):
        try:
            if cmd in ('start', 'stop'):
                self.apply_settings({'enabled': cmd == 'start'})
            elif cmd == 'skip':
                if self.track: self.stop_audio('skipped')
            elif cmd == 'settings':
                profile = json.loads(value) if isinstance(value, str) else value
                self.apply_settings(profile)
            elif cmd == 'reset_settings':
                defaults = dict(self.settings.defaults)
                self.apply_settings(defaults)
                self.settings.reset()
            elif cmd in SCHEMA:
                parsed = parse_command(cmd, value) if isinstance(value, str) else value
                self.apply_settings({cmd: parsed})
            elif cmd in ('play_required', 'play_special', 'play_advert'):
                kind = cmd.removeprefix('play_')
                if self.enabled and self.values[kind + '_enabled'] and self.kind != kind:
                    self.manual.add(kind)
                    self.retry_at = 0
            elif cmd in ('play_show', 'viewer_show'):
                if self.scheduler is None: return
                if cmd == 'viewer_show' and not self.auto_shows: return
                if not self.enabled or self.pending or self.busy or not self.online or self.status.get('status') != 'idle': return
                if cmd == 'viewer_show' and self.clock() < self.cooldown_until: return
                self.show_step = None
                self.show_waited = False
                self.pending = True
                if self.history: self.history.record_event('show', '', 'requested', cmd)
                LOG.info('Show requested (%s)', cmd)
        except (ValueError, TypeError, KeyError, RecursionError):
            self.error = 'Invalid command/settings profile: ' + str(cmd)

    def poll(self, now):
        if self.scheduler is None or now < self.poll_at: return
        self.poll_at = now + self.cfg['poll_seconds']
        try:
            self.status = self.scheduler.status()
            self.online = True
            self.idle_reads = self.idle_reads + 1 if self.status['status'] == 'idle' else 0
            if self.status['status'] != 'idle':
                if not self.busy: LOG.info('xSchedule playing: %s', self.status.get('step'))
                if self.observed_show is None:
                    self.observed_show = self.status.get('step', '')
                    if self.history:
                        self.history.record_event('show', self.observed_show, 'observed_active')
                self.busy = True
                self.show_hold_until = 0
                self.pending = False
            elif self.busy and now >= self.show_hold_until and self.idle_reads >= 2:
                if self.history:
                    self.history.record_event('show', self.observed_show or '',
                                              'returned_idle' if self.observed_show is not None else 'unconfirmed')
                self.observed_show = None
                self.busy = False
                self.resume_fade = True
                self.required.retry_at = 0  # first safe opportunity after a show
                self.cooldown_until = now + self.values['show_cooldown_seconds']
                LOG.info('xSchedule idle; radio can resume')
        except Exception as exc:
            if self.online or not self.error: LOG.warning('xSchedule status unavailable: %s', exc)
            self.online = False
            self.idle_reads = 0
            self.error = str(exc)

    def start_show(self, now):
        try:
            if self.show_step is None:
                self.show_step = self.scheduler.select()
            step = self.show_step
            if hasattr(self.scheduler, 'refresh'):
                step = self.scheduler.refresh(step)
                self.show_step = step
            self.update_reserve(force=True)
        except Exception as exc:
            if self.history: self.history.record_event('show', '', 'failed', type(exc).__name__)
            self.pending = False
            self.error = str(exc)
            LOG.warning('Unable to select show: %s', exc)
            return
        duration = show_duration(step, self.values['unknown_show_seconds'])
        if self.values['required_enabled'] and duration + self.required.reserve() >= self.values['required_max_seconds']:
            if self.history: self.history.record_event('show', step['name'], 'deferred', 'required interval')
            self.pending = False
            self.error = 'Show duration budget exceeds required interval; show deferred'
            return
        if self.required.due() or not self.required.fits(duration):
            if self.show_waited:
                # Refresh latency or a duration change can consume even a fresh window.
                self.pending = False
                self.error = 'Show cannot fit after required playback'
                if self.history: self.history.record_event('show', step['name'], 'deferred', self.error)
                return
            self.show_waited = True
            self.manual.add('required')
            return
        self.pending = False
        # Timeout is ambiguous: hold radio until status proves idle twice.
        self.busy = True
        self.idle_reads = 0
        self.show_hold_until = now + 8
        try:
            self.scheduler.start(step)
            if self.history: self.history.record_event('show', step['name'], 'accepted')
            self.error = ''
            LOG.info('Requested sequence: %s', step['name'])
        except Exception as exc:
            if self.history: self.history.record_event('show', step['name'], 'uncertain', type(exc).__name__)
            self.error = str(exc)
            LOG.warning('Show command uncertain or failed: %s', exc)
        self.show_hold_until = self.clock() + 8
        self.poll_at = 0

    def fade_out(self, now):
        if self.fade_started is None:
            self.fade_started = now
            self.fade_duration = self.values['fade_seconds']
            self.fade_origin = self.envelope
        self.apply_volume()
        self.mode = 'fading'
        if now - self.fade_started < self.fade_duration:
            return False
        self.stop_audio()
        return True

    def begin(self, kind, path):
        if self.analysis is not None: self.analysis.offer(path, urgent=True)
        self.kind, self.track = kind, path
        self.attack = self.values['music_fade_in_seconds']
        self.release = self.values['music_fade_out_seconds']
        self.track_gain = 0.0
        if (self.analysis is not None and self.values['normalization_enabled']
                and self.values['normalization_' + kind]):
            measured = self.analysis.lookup_ready(path)
            self.track_gain = track_gain_db(
                measured, target=self.values['normalization_target_lufs'],
                peak_ceiling=self.values['normalization_peak_dbtp'],
                max_boost=self.values['normalization_max_boost_db'],
                max_cut=self.values['normalization_max_cut_db'])
        self._last_level = None
        self.required_intact = True
        # Never fade audible speech. A return envelope is for music only.
        if self.resume_fade and kind == 'music' and self.values['return_fade_seconds']:
            self.attack = self.values['return_fade_seconds']
        self.audio.volume = 0 if kind == 'music' and self.attack else effective_volume(
            self.volume, self.values[kind + '_volume'], self.track_gain)
        self.audio.play(path)
        if self.history:
            result = self.analysis.lookup_ready(path) if self.analysis else None
            self.history.start(kind, path, title=(result or {}).get('title', ''),
                               artist=(result or {}).get('artist', ''),
                               duration=(result or {}).get('duration'),
                               gain_db=self.track_gain)
        self.resume_fade = False
        self.apply_volume()
        self.mode = kind
        self.error = ''
        LOG.info('Playing %s: %s', kind, path.name)

    def duration(self, path):
        result = self.analysis.lookup_ready(path) if self.analysis else None
        value = (result or {}).get('duration')
        return value if valid_duration(value) else None

    def update_reserve(self, force=False):
        if not self.values['required_enabled'] or not self.analysis:
            return
        if force or self.clock() >= self.reserve_at:
            paths = self.rotation.snapshot()['required']
            measured = max((self.duration(p) or 0 for p in paths), default=0)
            # An impossible clip must not cause back-to-back required plays.
            if measured + self.values['required_margin_seconds'] + self.values['fade_seconds'] >= self.values['required_max_seconds']:
                self.planning_warning = 'Required clip exceeds interval budget'
                self.required.measured_reserve = 0
            else:
                self.required.measured_reserve = measured
                self.planning_warning = ''
            self.reserve_at = self.clock() + 5

    def speech_fits(self, path):
        duration = self.duration(path) or self.values['required_reserve_seconds']
        return self.required.fits(duration)

    def play_category(self, kind):
        if kind == 'required' and round(self.volume * self.values['required_volume'] / 100) <= 0:
            self.required.fail('Required playout is muted; waiting for a positive volume')
            return False
        eligible = self.speech_fits if kind != 'required' and self.values['required_enabled'] else None
        path = self.rotation.choose(kind, eligible=eligible)
        if path is None:
            if kind == 'required': self.required.fail('Required library unavailable or empty')
            else: self.category_retry[kind] = self.clock() + 30
            return False
        try:
            self.begin(kind, path)
        except Exception as exc:
            self.error = str(exc)
            self.stop_audio('failed')
            if kind != 'required': self.category_retry[kind] = self.clock() + 30
            return False
        if kind != 'required': self.manual.discard(kind)
        return True

    def tick(self):
        now = self.clock()
        self.required.flush()
        self.poll(now)
        if self.scheduler is not None and (self.busy or not self.online):
            self.stop_audio()
            self.pending = False
            self.mode = 'show' if self.online and self.status.get('status') != 'idle' else 'waiting_for_xschedule'
            return
        if not self.enabled:
            self.stop_audio()
            self.mode = 'stopped'
            return
        if self.track is not None:
            self.apply_volume()
            self.audio.sync_volume()
            audible = self.audio.audible() if hasattr(self.audio, 'audible') else True
            if self.kind == 'required' and not audible:
                self.required_intact = False
            outcome = self.audio.outcome() if hasattr(self.audio, 'outcome') else ('complete' if self.audio.finished() else None)
            if outcome is not None:
                self.stop_audio(outcome)
                self.retry_at = now if outcome == 'complete' else now + .2
        self.update_reserve()
        lead = self.values['fade_seconds'] if self.kind == 'music' else 0
        required_wanted = self.values['required_enabled'] and (self.required.due() or 'required' in self.manual or not self.required.fits(lead))
        can_required = required_wanted and now >= self.required.retry_at
        if self.track is not None:
            pos, length = self.audio.position()
            remaining = max(0, length - pos) / 1000 if length > 0 else None
            if remaining is None and self.analysis:
                duration = self.duration(self.track)
                if duration: remaining = max(0, duration - pos / 1000)
            if self.kind == 'music' and can_required and ('required' in self.manual or self.required.interrupt_music(remaining)):
                if not self.fade_out(now): return
            elif self.pending and not required_wanted:
                if self.kind in ('required', 'special') or (self.kind == 'advert' and self.values['finish_advert']):
                    self.mode = 'show_queued'
                    return
                if not self.fade_out(now): return
            else:
                self.mode = self.kind
                return
        if can_required and self.play_category('required'):
            return
        # Keep a show request queued while required audio is due/unavailable.
        if self.pending and not required_wanted:
            self.start_show(now)
            self.mode = 'waiting_for_xschedule' if self.busy else 'radio_idle'
            return
        if now < self.retry_at:
            self.mode = 'radio_idle'
            return
        for kind in ('advert', 'special'):
            periodic = kind == 'special' and self.values['special_periodic'] and now >= self.special_at
            if self.values[kind + '_enabled'] and (kind in self.manual or periodic) and now >= self.category_retry[kind]:
                if self.play_category(kind): return
        try:
            selection = self.rotation.next(self.speech_fits if self.values['required_enabled'] else None)
            if selection is None:
                self.error = 'No playable files in enabled rotation categories'
                self.retry_at = now + 5
                self.mode = 'radio_idle'
                return
            self.begin(*selection)
        except Exception as exc:
            self.error = str(exc)
            LOG.warning('Audio selection/playback failed: %s', exc)
            self.stop_audio('failed')
            self.retry_at = now + 2
            self.mode = 'radio_idle'

    def snapshot(self):
        pos, length = self.audio.position() if self.track else (0, 0)
        metadata = self.analysis.lookup_ready(self.track) if self.track and self.analysis else None
        counts = ({kind: len(files) for kind, files in self.rotation.libraries.snapshot().items()}
                  if self.rotation.libraries else self.rotation.counts)
        state = {k: ('ON' if v else 'OFF') if type(v) is bool else v for k, v in self.values.items()}
        state.update({'mode': self.mode, 'track': self.status.get('step', '') if self.mode == 'show' else (self.track.name if self.track else ''),
                      'category': self.kind or ('show' if self.mode == 'show' else ''),
                      'position_ms': self.status.get('positionms', 0) if self.mode == 'show' else pos,
                      'duration_ms': self.status.get('lengthms', 0) if self.mode == 'show' else length,
                      'remaining_ms': max(0, length - pos) if self.track and length > 0 else None,
                      'title': (metadata or {}).get('title') or (self.track.stem if self.track else ''),
                      'artist': (metadata or {}).get('artist', ''),
                      'analysis_available': False,
                      'xschedule': 'ON' if self.online else 'OFF', 'xschedule_enabled': self.scheduler is not None,
                      **{k + '_count': count for k, count in counts.items()},
                      'library_diagnostics': list(self.rotation.libraries.diagnostics) if self.rotation.libraries else [],
                      'library_last_scan_utc': self.rotation.libraries.last_scan_utc if self.rotation.libraries else None,
                      'uptime_seconds': max(0, int(self.clock() - self.started_at)),
                      'last_successful_playback_utc': self.last_successful_playback_utc,
                      'settings_error': self.settings.error, 'error': self.error,
                      'requested_vlc_volume': self._last_level if self.track else 0,
                      'track_attenuation_db': self.track_gain,
                      'planning_warning': self.planning_warning,
                      'required_budget_seconds': self.required.reserve(),
                      'pending_show': self.pending, 'pending_categories': sorted(self.manual)})
        state.update(self.required.snapshot())
        if self.analysis is not None: state.update(self.analysis.snapshot())
        if self.history is not None: state.update(self.history.snapshot())
        return state

    def close(self, *, flush_settings=True):
        self.stop_audio('interrupted')
        if flush_settings: self.settings.flush(force=True)
        self.required.flush(force=True)
