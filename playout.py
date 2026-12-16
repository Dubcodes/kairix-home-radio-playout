"""Deadline policy and completion records, independent of audio and integrations."""
from datetime import datetime, timezone
import math
import re
from pathlib import Path
import time

from persistence import atomic_json, read_json


def utc_text(timestamp):
    if timestamp is None:
        return None
    return datetime.fromtimestamp(max(0, round(timestamp)), timezone.utc).isoformat()


def valid_timestamp(value):
    return type(value) in (int, float) and math.isfinite(value) and 0 <= value <= 253402300799


class RequiredSchedule:
    """Conservative elapsed age: clock rollback never postpones an existing deadline."""
    def __init__(self, settings, path=None, *, clock=time.monotonic, wall=time.time):
        self.settings, self.clock, self.wall = settings, clock, wall
        self.path = Path(path) if path is not None else None
        self.last_success = None
        self.anchor = None
        self.measured_reserve = 0
        self.prompt = False
        self.error = ''
        self.uncertain = False
        self.retry_at = 0
        self._pending_record = None
        self._write_retry = 0
        if self.path is not None:
            try:
                record = read_json(self.path)
                if not isinstance(record, dict) or type(record.get('schema_version')) is not int or record.get('schema_version') != 1:
                    raise ValueError('Invalid required completion record')
                last, anchor = record.get('last_success_utc'), record.get('started_utc')
                if not valid_timestamp(anchor) or (last is not None and not valid_timestamp(last)):
                    raise ValueError('Invalid required timestamp')
                if last is not None and record.get('last_result', 'complete') != 'complete':
                    raise ValueError('Required record does not describe a successful completion')
                self.last_success, self.anchor = last, anchor
            except FileNotFoundError:
                pass
            except (OSError, ValueError, TypeError):
                self.uncertain = True
                self.error = 'Required completion record invalid; prompt playout needed'
        reference = self.last_success if self.last_success is not None else self.anchor
        if reference is not None and reference > self.wall():
            self.uncertain = True
            self.error = 'Required timestamp is in the future; prompt playout needed'
        self._base_age = max(0, self.wall() - reference) if reference is not None else 0
        self._base_mono = self.clock()

    @property
    def values(self):
        return self.settings.values

    def start(self):
        if not self.values['required_enabled']:
            return
        if self.anchor is None:
            self.anchor = self.wall()
            self._base_age, self._base_mono = 0, self.clock()
            if not self.uncertain:
                self._record()
        self.prompt = self.prompt or self.values['required_on_start'] or self.uncertain

    def age(self):
        reference = self.last_success if self.last_success is not None else self.anchor
        wall_age = max(0, self.wall() - reference) if reference is not None else 0
        now = self.clock()
        age = max(wall_age, self._base_age + max(0, now - self._base_mono))
        self._base_age, self._base_mono = age, now
        return age

    def due(self):
        return self.values['required_enabled'] and (self.prompt or self.uncertain or self.age() >= self.values['required_target_seconds'])

    def reserve(self):
        return max(self.measured_reserve, self.values['required_reserve_seconds']) + self.values['required_margin_seconds']

    def fits(self, duration):
        return not self.values['required_enabled'] or self.age() + max(0, duration) + self.reserve() < self.values['required_max_seconds']

    def interrupt_music(self, remaining):
        if not self.values['required_enabled']:
            return False
        if self.prompt or self.uncertain or not self.fits(self.values['fade_seconds']):
            return True
        return self.due() and (remaining is None or not self.fits(remaining))

    def fail(self, reason):
        self.error = reason
        slack = self.values['required_max_seconds'] - self.age() - self.reserve() - self.values['fade_seconds']
        self.retry_at = self.clock() + max(5, min(30, slack / 2))

    def completed(self):
        self.last_success = self.wall()
        self.anchor = self.last_success
        self._base_age, self._base_mono = 0, self.clock()
        self.prompt = self.uncertain = False
        self.error = ''
        self.retry_at = 0
        self._record()  # completion is critical, never debounced

    def _record(self):
        self._pending_record = {'schema_version': 1, 'last_success_utc': self.last_success, 'started_utc': self.anchor,
                                'last_result': 'complete' if self.last_success is not None else None}
        self._write_retry = 0
        self.flush()

    def flush(self, *, force=False):
        if self.path is None or self._pending_record is None:
            return
        if not force and self.clock() < self._write_retry:
            return
        try:
            atomic_json(self.path, self._pending_record)
        except OSError:
            self.error = 'Required completion persistence failed; restart may repeat announcement'
            self._write_retry = self.clock() + 5
            return
        self._pending_record = None
        if self.error.startswith('Required completion persistence failed'):
            self.error = ''

    def snapshot(self):
        active = self.values['required_enabled']
        age = self.age()
        now = self.wall()
        return {
            'required_last_success_utc': utc_text(self.last_success),
            'required_next_due_utc': utc_text(now if self.prompt or self.uncertain else now + self.values['required_target_seconds'] - age) if active else None,
            'required_deadline_utc': utc_text(now + self.values['required_max_seconds'] - age) if active else None,
            'required_due': self.due(),
            'required_overdue': active and (self.uncertain or age >= self.values['required_max_seconds']),
            'required_error': self.error,
            'required_record_pending': self._pending_record is not None and self.path is not None,
        }


def valid_duration(value):
    return type(value) in (int, float) and 0 < value <= 86400 and math.isfinite(value)


def show_duration(step, fallback):
    """Prefer xSchedule milliseconds. Limit a single sequence to one day."""
    ms = step.get('lengthms')
    if isinstance(ms, str) and re.fullmatch(r'[0-9]{1,8}(?:[.][0-9]{1,6})?', ms):
        ms = float(ms)
    if type(ms) in (int, float) and 0 < ms <= 86400000:
        return ms / 1000
    seconds = step.get('duration_seconds')
    if valid_duration(seconds):
        return seconds
    length = step.get('length')
    if isinstance(length, str):
        match = re.fullmatch(r'(?:(?:([0-9]{1,2}):([0-5][0-9]))|([0-9]{1,4})):([0-5][0-9](?:[.][0-9]{1,9})?)', length)
        if match:
            hours, minutes, total_minutes, seconds = match.groups()
            value = int(hours or 0)*3600 + int(minutes or total_minutes)*60 + float(seconds)
            if valid_duration(value):
                return value
    return fallback
