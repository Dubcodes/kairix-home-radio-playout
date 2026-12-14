"""Read-only FFmpeg measurements. Call off the playback thread.

This adapter does not apply gain or trim media. Invalid measurements fail closed.
"""
from dataclasses import asdict, dataclass
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import threading
import time

SCHEMA_VERSION = 1


@dataclass(frozen=True)
class Parameters:
    threshold_db: float = -55
    minimum_silence: float = .15

    def __post_init__(self):
        if not math.isfinite(self.threshold_db) or not -100 <= self.threshold_db <= -20:
            raise ValueError('Invalid silence threshold')
        if not math.isfinite(self.minimum_silence) or not .01 <= self.minimum_silence <= 5:
            raise ValueError('Invalid minimum silence')


def identity(path, parameters):
    path = Path(path).resolve()
    stat = path.stat()
    return {'path': os.path.normcase(str(path)), 'size': stat.st_size,
            'mtime_ns': stat.st_mtime_ns, 'schema_version': SCHEMA_VERSION,
            'parameters': asdict(parameters)}


def boundaries(log, duration):
    """Only contiguous edge silence; internal pauses are never trim candidates."""
    start = None
    intervals = []
    for match in re.finditer(r'silence_(start|end):\s*([-+\d.eE]+)', log):
        number = float(match[2])
        if not math.isfinite(number) or number < 0 or number > duration + .1:
            raise ValueError('Invalid silence measurement')
        if match[1] == 'start':
            if start is not None: raise ValueError('Overlapping silence measurements')
            start = number
        else:
            if start is None or number < start: raise ValueError('Unpaired silence boundary')
            intervals.append((start, min(number, duration)))
            start = None
    if start is not None:
        intervals.append((start, duration))
    leading = intervals[0][1] if intervals and intervals[0][0] <= .001 else 0
    trailing = duration - intervals[-1][0] if intervals and intervals[-1][1] >= duration - .001 else 0
    # An all-silent track has no safe audible region to retain.
    if leading + trailing >= duration:
        return 0.0, 0.0
    return leading, trailing


def run_tool(argv, cancel, timeout):
    """One cancellable child, argv only; hidden on Windows and never shell-expanded."""
    flags = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0
    process = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, creationflags=flags)
    deadline = time.monotonic() + timeout
    chunks = [[], []]
    size = 0
    overflow = threading.Event()
    guard = threading.Lock()

    def drain(stream, output):
        nonlocal size
        while True:
            chunk = stream.read(65536)
            if not chunk: break
            with guard:
                size += len(chunk)
                if size <= 4_000_000: output.append(chunk)
                else: overflow.set()

    readers = [threading.Thread(target=drain, args=(stream, output), daemon=True)
               for stream, output in ((process.stdout, chunks[0]), (process.stderr, chunks[1]))]
    for reader in readers: reader.start()
    try:
        while process.poll() is None or any(reader.is_alive() for reader in readers):
            if cancel.is_set(): raise InterruptedError('Analysis cancelled')
            if time.monotonic() >= deadline: raise TimeoutError('Analysis timed out')
            if overflow.is_set(): raise ValueError('Analysis output too large')
            time.sleep(.02)
        if overflow.is_set(): raise ValueError('Analysis output too large')
        if process.returncode: raise ValueError('Audio analysis tool failed')
        return (b''.join(chunks[0]).decode('utf-8', errors='replace'),
                b''.join(chunks[1]).decode('utf-8', errors='replace'))
    finally:
        if process.poll() is None: process.kill()
        process.wait(timeout=5)
        for reader in readers: reader.join(timeout=1)
        process.stdout.close()
        process.stderr.close()


def analyze(path, *, parameters=None, ffmpeg='ffmpeg', ffprobe='ffprobe',
            cancel=None, timeout=120):
    parameters = parameters or Parameters()
    cancel = cancel or threading.Event()
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError('Invalid analysis timeout')
    if not shutil.which(ffmpeg) or not shutil.which(ffprobe):
        raise FileNotFoundError('Optional FFmpeg/FFprobe unavailable')
    path = Path(path).resolve()
    before = identity(path, parameters)
    probe, _ = run_tool([ffprobe, '-v', 'error', '-select_streams', 'a:0',
                         '-show_entries', 'stream=duration:stream_tags=title,artist:format=duration:format_tags=title,artist',
                         '-of', 'json', str(path)], cancel, timeout)
    metadata = json.loads(probe)
    if not isinstance(metadata, dict): raise ValueError('Invalid probe document')
    streams = metadata.get('streams', [])
    if not isinstance(streams, list) or not streams or not isinstance(streams[0], dict):
        raise ValueError('No valid audio stream')
    fmt = metadata.get('format', {})
    if not isinstance(fmt, dict): raise ValueError('Invalid format metadata')
    try: duration = float(streams[0].get('duration', fmt.get('duration', 0)))
    except (TypeError, ValueError) as exc: raise ValueError('Invalid duration') from exc
    if not math.isfinite(duration) or duration <= 0: raise ValueError('Invalid duration')
    filters = (f'silencedetect=noise={parameters.threshold_db}dB:d={parameters.minimum_silence},'
               'loudnorm=I=-16:TP=-1:LRA=11:print_format=json')
    _, log = run_tool([ffmpeg, '-hide_banner', '-nostdin', '-nostats', '-threads', '1',
                       '-i', str(path), '-map', '0:a:0', '-vn', '-sn', '-dn',
                       '-af', filters, '-f', 'null', '-'], cancel, timeout)
    reports = re.findall(r'\{[^{}]*"input_i"[^{}]*\}', log)
    if len(reports) != 1: raise ValueError('Missing loudness report')
    report = json.loads(reports[0])
    try:
        loudness = {name: float(report[key]) for name, key in
                    [('lufs', 'input_i'), ('true_peak_dbtp', 'input_tp'), ('loudness_range', 'input_lra')]}
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError('Invalid loudness report') from exc
    # Silence and some very short clips yield -inf: never use those for gain/trim.
    if not all(math.isfinite(v) for v in loudness.values()):
        raise ValueError('Non-finite loudness measurements')
    leading, trailing = boundaries(log, duration)
    if identity(path, parameters) != before:
        raise ValueError('Audio changed during analysis')
    format_tags, stream_tags = fmt.get('tags', {}), streams[0].get('tags', {})
    if not isinstance(format_tags, dict) or not isinstance(stream_tags, dict):
        raise ValueError('Invalid media tags')
    tags = dict(format_tags, **stream_tags)
    tags = {k.lower(): str(v) for k, v in tags.items()}
    return dict(before, **loudness, duration=duration, leading_silence=leading,
                trailing_silence=trailing, title=tags.get('title', path.stem),
                artist=tags.get('artist', ''))
