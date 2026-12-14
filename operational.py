"""Shared operational schema for config defaults, MQTT profiles and future editor."""
import copy
import math
from pathlib import Path
import shutil
import threading
import time

from persistence import atomic_json, read_json

# key: (default, lower, upper, label). Bounds of None denote strict booleans.
SCHEMA = {
    'enabled': (False, None, None, 'Radio'),
    'auto_shows': (True, None, None, 'Automatic shows'),
    'volume': (80, 0, 100, 'VLC master volume — radio player only'),
    'music_min': (1, 0, 100, 'Minimum music tracks'),
    'music_max': (2, 0, 100, 'Maximum music tracks'),
    'advert_min': (1, 0, 100, 'Minimum advertisements'),
    'advert_max': (2, 0, 100, 'Maximum advertisements'),
    'music_enabled': (True, None, None, 'Music enabled'),
    'advert_enabled': (True, None, None, 'Advertisements enabled'),
    'special_enabled': (False, None, None, 'Specials enabled'),
    'required_enabled': (False, None, None, 'Required playouts enabled'),
    'music_volume': (100, 0, 100, 'Music volume'),
    'advert_volume': (100, 0, 100, 'Advertisement volume'),
    'special_volume': (100, 0, 100, 'Special volume'),
    'required_volume': (100, 0, 100, 'Required playout volume'),
    'normalization_enabled': (False, None, None, 'Loudness attenuation enabled'),
    'normalization_music': (True, None, None, 'Music loudness attenuation'),
    'normalization_advert': (False, None, None, 'Advertisement loudness attenuation'),
    'normalization_special': (False, None, None, 'Special loudness attenuation'),
    'normalization_required': (False, None, None, 'Required loudness attenuation'),
    'normalization_target_lufs': (-16.0, -30, -8, 'Target integrated LUFS'),
    'normalization_peak_dbtp': (-1.0, -12, 0, 'True peak ceiling dBTP'),
    'normalization_max_boost_db': (6.0, 0, 24, 'Maximum requested boost dB'),
    'normalization_max_cut_db': (18.0, 0, 30, 'Maximum attenuation dB'),
    'repeat_avoidance': (False, None, None, 'Avoid recently completed tracks'),
    'fade_seconds': (1.5, 0, 60, 'Music interruption fade seconds'),
    'return_fade_seconds': (0.0, 0, 60, 'Radio resumption fade seconds'),
    'music_fade_in_seconds': (0.0, 0, 60, 'Music start fade seconds'),
    'music_fade_out_seconds': (0.0, 0, 60, 'Music end fade seconds'),
    'finish_advert': (True, None, None, 'Finish current advertisement'),
    'show_cooldown_seconds': (120.0, 0, 86400, 'Automatic show cooldown seconds'),
    'special_periodic': (False, None, None, 'Periodic specials'),
    'special_interval_seconds': (1800.0, 1, 86400, 'Special interval seconds'),
    'required_on_start': (True, None, None, 'Required playout on station start'),
    'required_target_seconds': (3000.0, 1, 86400, 'Required target interval seconds'),
    'required_max_seconds': (3600.0, 1, 86400, 'Required maximum interval seconds'),
    'required_reserve_seconds': (60.0, 1, 3600, 'Required clip duration reserve seconds'),
    'required_margin_seconds': (30.0, 0, 600, 'Required deadline safety margin seconds'),
    'unknown_show_seconds': (600.0, 1, 86400, 'Unknown show duration budget seconds'),
}


def validate(values):
    for key, (default, low, high, _) in SCHEMA.items():
        value = values[key]
        if low is None:
            valid = type(value) is bool
        else:
            valid = (type(value) in (int, float) and math.isfinite(value)
                     and low <= value <= high
                     and (type(default) is not int or type(value) is int))
        if not valid:
            raise ValueError('Invalid operational setting: ' + key)
    for category in ('music', 'advert'):
        if values[category + '_min'] > values[category + '_max']:
            raise ValueError(category + ' minimum exceeds maximum; use an atomic settings profile')
    if values['required_target_seconds'] > values['required_max_seconds']:
        raise ValueError('Required target interval exceeds maximum interval')
    if values['required_reserve_seconds'] + values['required_margin_seconds'] + values['fade_seconds'] >= values['required_max_seconds']:
        raise ValueError('Required reserve, margin and interruption fade must fit inside maximum interval')


def defaults_from_config(cfg):
    values = {key: spec[0] for key, spec in SCHEMA.items()}
    values['enabled'] = cfg.get('auto_start', False)
    for key in ('volume', 'fade_seconds', 'finish_advert', 'show_cooldown_seconds'):
        if key in cfg:
            values[key] = cfg[key]
    for kind in ('music', 'advert'):
        pair = cfg.get(kind + '_per_cycle', [1, 2])
        values[kind + '_min'], values[kind + '_max'] = pair
    supplied = cfg.get('operational_defaults', {})
    if not isinstance(supplied, dict) or set(supplied) - SCHEMA.keys():
        raise ValueError('Invalid operational_defaults keys')
    values.update(supplied)
    validate(values)
    return values


class Settings:
    """Main-thread-owned overrides. Five-second debounce; failed writes retry slowly."""
    def __init__(self, cfg, path=None, *, clock=time.monotonic, legacy=None):
        self.defaults = defaults_from_config(cfg)
        self.lock = threading.Lock()
        self.values = dict(self.defaults)
        self.path = Path(path) if path is not None else None
        self.clock = clock
        self.document = {'schema_version': 1, 'overrides': {}}
        self.error = ''
        self.due = None
        self.corrupt = False
        self._saved = {}
        if self.path is not None:
            self._load(legacy)

    def _decode(self, document):
        if (not isinstance(document, dict) or type(document.get('schema_version')) is not int or document.get('schema_version') != 1
                or not isinstance(document.get('overrides'), dict)):
            raise ValueError('Invalid settings document')
        values = dict(self.defaults)
        values.update({k: v for k, v in document['overrides'].items() if k in SCHEMA})
        validate(values)
        return values

    def _load(self, legacy):
        try:
            document = read_json(self.path)
        except FileNotFoundError:
            if legacy is None:
                return
            try:
                old = read_json(legacy)
                if not isinstance(old, dict):
                    raise ValueError('Invalid recovery record')
                self.update({k: old[k] for k in ('enabled', 'auto_shows', 'volume') if k in old})
            except FileNotFoundError:
                pass
            except (OSError, ValueError, TypeError):
                self.error = 'Legacy recovery record invalid; using installation defaults'
            return
        except (OSError, ValueError):
            document = None
        try:
            self.values = self._decode(document)
        except (ValueError, TypeError):
            self.corrupt = True
            self.error = 'Settings invalid; using backup or installation defaults'
            try:
                document = read_json(self.path.with_name(self.path.name + '.bak'))
                self.values = self._decode(document)
            except (OSError, ValueError, TypeError):
                return
        self.document = document
        self._saved = copy.deepcopy(document['overrides'])

    def update(self, changes):
        with self.lock:
            if not isinstance(changes, dict) or set(changes) - SCHEMA.keys():
                raise ValueError('Unknown settings profile keys')
            candidate = dict(self.values, **changes)
            validate(candidate)  # validate the whole profile before changing anything
            changed = {k: v for k, v in changes.items() if self.values[k] != v}
            if not changed:
                return False
            self.values = candidate
            self.document['overrides'].update(changed)
            self.due = self.clock() + 5
            return True

    def reset(self):
        with self.lock:
            self.values = dict(self.defaults)
            self.document['overrides'] = {k: v for k, v in self.document['overrides'].items() if k not in SCHEMA}
            if self.document['overrides'] != self._saved:
                self.due = self.clock() + 5

    def flush(self, *, force=False):
        with self.lock:
            if self.due is None or (not force and self.clock() < self.due):
                return
            if self.document['overrides'] == self._saved or self.path is None:
                self.due = None
                return
            document = copy.deepcopy(self.document)
            corrupt = self.corrupt
        try:
            if corrupt and self.path.exists():
                shutil.copyfile(self.path, self.path.with_name(self.path.name + '.corrupt'))
            atomic_json(self.path, document, backup=not corrupt)
        except OSError:
            with self.lock:
                self.error = 'Unable to persist operational settings; retrying in 5 seconds'
                self.due = self.clock() + 5
            return
        with self.lock:
            self._saved = document['overrides']
            self.corrupt = False
            self.error = ''
            if self.document['overrides'] == self._saved:
                self.due = None


def parse_command(key, payload):
    """Strict scalar MQTT/CLI parsing; atomic profiles already use JSON types."""
    spec = SCHEMA[key]
    if spec[1] is None:
        if payload not in ('ON', 'OFF'):
            raise ValueError('Expected ON or OFF')
        return payload == 'ON'
    try:
        value = float(payload)
        if type(spec[0]) is int:
            # MQTT number publishers may serialize integral values as "40.0".
            if not math.isfinite(value) or not value.is_integer():
                raise ValueError('Expected an integral number')
            return int(value)
        return value
    except (ValueError, TypeError):
        raise ValueError('Invalid numeric setting: ' + key) from None
