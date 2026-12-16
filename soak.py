"""Offline scheduling exercise. No audio devices, media scans or network."""
import argparse
from collections import Counter
import json
import logging
import multiprocessing
from pathlib import Path
import random
import tempfile
import threading
import time
import tracemalloc

from configuration import DEFAULTS, FOLDERS
from coordinator import Controller
from playback_history import PlaybackHistory
from operational import Settings
from playout import RequiredSchedule
from radio import BoundedFileHandler, CommandQueue


class Station:
    diagnostics = ()
    last_scan_utc = None
    volume = 80
    until = 0
    online = True
    now = 0

    def __init__(self):
        self.counts = Counter()
        self.files = {k: tuple(Path(k, f'{i}.wav') for i in range(3)) for k in FOLDERS}

    def snapshot(self): return self.files
    def clock(self): return self.now
    def wall(self): return 1700000000 + self.now
    def set_volume(self, level): self.volume = level
    def sync_volume(self): pass
    def stop(self): pass

    def play(self, path):
        assert self.now >= self.until
        self.kind = path.parent.name
        self.started = self.now
        self.duration = 18 if self.kind == 'music' else 4
        self.counts['starts'] += 1
        if self.counts['starts'] % 97 == 0:
            self.counts['failures'] += 1
            raise OSError('simulated corrupt file')

    def position(self):
        return (self.now - self.started)*1000, self.duration*1000

    def outcome(self):
        if self.now >= self.started + self.duration:
            self.counts[self.kind] += 1
            return 'complete'

    def status(self):
        if not self.online: raise TimeoutError('simulated disconnect')
        return {'status': 'playing' if self.now < self.until else 'idle'}

    def select(self): return {'name': 'synthetic', 'lengthms': '10000'}

    def start(self, step):
        self.until = self.now + 10
        self.counts['shows_started'] += 1


def run(seconds, realtime):
    random.seed(17)
    sim = Station()
    cfg = dict(DEFAULTS, auto_start=True, operational_defaults=dict(
        special_enabled=True, special_periodic=True, special_interval_seconds=90,
        required_enabled=True, required_target_seconds=150, required_max_seconds=200,
        required_margin_seconds=5, required_reserve_seconds=10))
    queue = CommandQueue(256)
    tracemalloc.start()
    start = time.monotonic()
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        log = BoundedFileHandler(root/'soak.log', maxBytes=100000, backupCount=1)
        logger = logging.getLogger('radio')
        logger.addHandler(log)
        logger.setLevel(logging.INFO)
        overdue = False
        maximum = 0
        baseline = 0
        for t in range(seconds):
            if realtime: time.sleep(max(0, start + t - time.monotonic()))
            sim.now = t
            if t % 600 == 0:
                if t:
                    c.close()
                    history.close()
                    sim.counts['restarts'] += 1
                settings = Settings(cfg, root/'settings.json', clock=sim.clock)
                required = RequiredSchedule(settings, root/'required.json', clock=sim.clock, wall=sim.wall)
                history = PlaybackHistory(root/'history.sqlite', max_entries=250, max_bytes=100000,
                                          clock=sim.clock, wall=sim.wall)
                c = Controller(cfg, sim, sim, sim.clock, sim, settings, required, sim.wall, history=history)
            if t == sim.until and t: sim.counts['shows_completed'] += 1
            sim.online = t % 503 not in (80, 81, 82)
            if t % 400 in (60, 90):
                sim.files['music'] = () if t % 400 == 60 else (Path('music/new.wav'),)
            if t % 67 == 5:
                for _ in range(8): c.command('play_show')
            if t % 19 == 0 and t % 300 >= 15:
                queue.put_nowait(('volume', 40 + t % 51))
            if not queue.empty(): c.command(*queue.get_nowait())
            before = time.perf_counter()
            c.tick()
            maximum = max(maximum, time.perf_counter() - before)
            late = required.age() >= 200
            if late and not overdue:
                sim.counts['misses'] += 1
                print('Deadline', t, c.mode, required.error, 'retry in', required.retry_at-t)
            overdue = late
            sim.counts['pending_peak'] = max(len(history.pending), sim.counts['pending_peak'])
            settings.flush()
            history.flush()
            if t == 59: baseline = tracemalloc.get_traced_memory()[0]
        c.close()
        history.close()
        logger.removeHandler(log)
        log.close()
        current, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        print(json.dumps(dict(sim.counts, seconds=seconds, realtime=realtime, misses=sim.counts['misses'],
                         max_tick_ms=round(maximum*1000, 3), threads=threading.active_count(),
                         children=len(multiprocessing.active_children()), peak_bytes=peak,
                         growth_since_minute=current-baseline, db_bytes=history.path.stat().st_size,
                         log_bytes=sum(p.stat().st_size for p in root.glob('soak.log*')))))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--seconds', type=int, default=86400)
    parser.add_argument('--realtime', action='store_true')
    args = parser.parse_args()
    run(args.seconds, args.realtime)
