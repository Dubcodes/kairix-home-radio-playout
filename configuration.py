"""Versioned private configuration; paths are relative to the config directory."""
import copy
import json
import math
import os
from pathlib import Path
import shutil
from operational import defaults_from_config

SCHEMA_VERSION = 2
FOLDERS = {'music': 'Music', 'advert': 'Advertisements',
           'special': 'Specials', 'required': 'Required Playouts'}
DEFAULTS = {
    'schema_version': SCHEMA_VERSION,
    **{kind + '_folders': [folder] for kind, folder in FOLDERS.items()},
    'music_per_cycle': [1, 2], 'advert_per_cycle': [1, 2],
    'recursive_scan': True, 'library_refresh_seconds': 30,
    'library_max_entries': 10000, 'library_scan_seconds': 5,
    'analysis_enabled': False, 'ffmpeg_path': 'ffmpeg', 'ffprobe_path': 'ffprobe',
    'analysis_concurrency': 1, 'analysis_timeout_seconds': 120,
    'analysis_queue_limit': 256, 'analysis_cache_entries': 10000,
    'analysis_cache_max_bytes': 50_000_000, 'analysis_cache_retention_days': 90,
    'analysis_failure_retry_seconds': 3600, 'analysis_silence_db': -55,
    'analysis_minimum_silence': .15,
    'history_enabled': False, 'history_retention_days': 30,
    'history_max_entries': 10000, 'history_recent_limit': 100,
    'history_max_bytes': 50_000_000,
    'log_max_bytes': 5_000_000, 'log_backups': 5,
    'watchdog_max_bytes': 5_000_000, 'watchdog_backups': 5,
    'volume': 80, 'fade_seconds': 1.5, 'finish_advert': True,
    'show_cooldown_seconds': 120, 'poll_seconds': .5, 'auto_start': False,
    'audio_device_id': '',
    'xschedule': {'enabled': False, 'url': 'http://127.0.0.1:80',
                  'playlist': 'Christmas Shows', 'timeout_seconds': 1.5},
    'mqtt': {'enabled': False, 'host': '', 'port': 1883, 'username': '',
             'password': '', 'tls': False, 'publish_progress': False,
             'topic': 'christmas/radio',
             'device_id': 'christmas_radio'},
}

NUMERIC_RANGES = {
    'volume': (0, 100), 'fade_seconds': (0, 60),
    'show_cooldown_seconds': (0, 86400), 'poll_seconds': (.05, 60),
    'library_refresh_seconds': (1, 86400), 'library_scan_seconds': (.01, 60),
    'library_max_entries': (1, 1000000),
    'analysis_concurrency': (1, 2), 'analysis_timeout_seconds': (1, 3600),
    'analysis_queue_limit': (1, 10000), 'analysis_cache_entries': (1, 100000),
    'analysis_cache_max_bytes': (100000, 1000000000),
    'analysis_cache_retention_days': (1, 3650),
    'analysis_failure_retry_seconds': (60, 86400),
    'analysis_silence_db': (-100, -20), 'analysis_minimum_silence': (.01, 5),
    'history_retention_days': (1, 3650), 'history_max_entries': (1, 100000),
    'history_recent_limit': (0, 10000), 'log_max_bytes': (100000, 100000000),
    'history_max_bytes': (100000, 1000000000),
    'log_backups': (0, 20), 'watchdog_max_bytes': (100000, 100000000),
    'watchdog_backups': (0, 20), 'xschedule.timeout_seconds': (.05, 60),
    'mqtt.port': (1, 65535),
}
INTEGER_FIELDS = {'library_max_entries', 'analysis_concurrency', 'analysis_queue_limit',
                  'analysis_cache_entries', 'analysis_cache_max_bytes',
                  'analysis_cache_retention_days', 'history_retention_days',
                  'history_max_entries', 'history_recent_limit', 'log_max_bytes',
                  'history_max_bytes',
                  'log_backups', 'watchdog_max_bytes', 'watchdog_backups'}


def validate_ratio(value, key):
    if (not isinstance(value, (list, tuple)) or len(value) != 2
            or any(type(v) is not int for v in value)
            or not 0 <= value[0] <= value[1] <= 100):
        raise ValueError(key + ' must be [min,max] with 0 <= min <= max <= 100')


def normalize(raw):
    if not isinstance(raw, dict):
        raise ValueError('Configuration must be a JSON object')
    version = raw.get('schema_version', 1)
    if type(version) is not int or version not in (1, SCHEMA_VERSION):
        raise ValueError('Unsupported configuration schema_version')
    cfg = copy.deepcopy(DEFAULTS)
    cfg.update(copy.deepcopy(raw))
    for key in ('xschedule', 'mqtt'):
        supplied = raw.get(key, {})
        if not isinstance(supplied, dict):
            raise ValueError(key + ' must be an object')
        cfg[key] = dict(DEFAULTS[key], **supplied)
    # v0.1.x always used xSchedule; do not silently disable working installations.
    if version == 1 and 'xschedule' in raw:
        cfg['xschedule']['enabled'] = raw['xschedule'].get('enabled', True)
    cfg['schema_version'] = SCHEMA_VERSION
    for kind in FOLDERS:
        key, old = kind + '_folders', kind + '_folder'
        if key not in raw and old in raw:
            cfg[key] = [raw[old]]
        cfg.pop(old, None)
        paths = cfg[key]
        if (not isinstance(paths, list) or
                any(not isinstance(p, str) or not p.strip() for p in paths)):
            raise ValueError(key + ' must be an array of nonempty paths (or [])')
    for key in ('music_per_cycle', 'advert_per_cycle'):
        validate_ratio(cfg[key], key)
    for key, (low, high) in NUMERIC_RANGES.items():
        if '.' in key: continue
        val = cfg[key]
        if (type(val) not in (int, float) or not math.isfinite(val)
                or not low <= val <= high):
            raise ValueError('Invalid ' + key)
    for key in INTEGER_FIELDS:
        if type(cfg[key]) is not int: raise ValueError(key + ' must be an integer')
    for key in ('recursive_scan', 'finish_advert', 'auto_start', 'analysis_enabled', 'history_enabled'):
        if type(cfg[key]) is not bool:
            raise ValueError(key + ' must be a boolean')
    for key in ('ffmpeg_path', 'ffprobe_path'):
        if not isinstance(cfg[key], str) or not cfg[key].strip(): raise ValueError('Invalid ' + key)
    for section in ('mqtt', 'xschedule'):
        if type(cfg[section]['enabled']) is not bool:
            raise ValueError(section + '.enabled must be a boolean')
    if type(cfg['mqtt']['publish_progress']) is not bool:
        raise ValueError('mqtt.publish_progress must be a boolean')
    port = cfg['mqtt']['port']
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError('mqtt.port must be an integer from 1 to 65535')
    if type(cfg['mqtt']['tls']) is not bool:
        raise ValueError('mqtt.tls must be a boolean')
    timeout = cfg['xschedule']['timeout_seconds']
    low, high = NUMERIC_RANGES['xschedule.timeout_seconds']
    if type(timeout) not in (int, float) or not math.isfinite(timeout) or not low <= timeout <= high:
        raise ValueError('Invalid xschedule.timeout_seconds')
    defaults_from_config(cfg)
    return cfg


def load_config(path, *, migrate=False, create_folders=False):
    path = Path(path).resolve()
    raw = json.loads(path.read_text(encoding='utf-8-sig'))
    cfg = normalize(raw)
    resolved = {}
    for kind in FOLDERS:
        paths = []
        for folder in cfg[kind + '_folders']:
            expanded = os.path.expandvars(folder)
            if not expanded.strip():
                raise ValueError('Expanded folder path must not be empty')
            p = Path(expanded).expanduser()
            paths.append(p if p.is_absolute() else path.parent / p)
        resolved[kind + '_folders'] = paths
    if migrate and cfg != raw:
        # Keep three original-byte backups, then replace atomically. Failure aborts
        # startup rather than running with silently different settings on disk.
        for n in (2, 1):
            source = path.with_name(path.name + f'.bak.{n}')
            if source.exists():
                os.replace(source, path.with_name(path.name + f'.bak.{n + 1}'))
        shutil.copy2(path, path.with_name(path.name + '.bak.1'))
        temp = path.with_name(path.name + '.tmp')
        try:
            temp.write_text(json.dumps(cfg, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)
    if create_folders:
        for folder in FOLDERS.values():
            (path.parent / folder).mkdir(exist_ok=True)
    cfg.update(resolved)
    return cfg
