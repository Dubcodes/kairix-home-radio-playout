"""Optional bounded analysis worker with RAM lookups and batched SQLite writes."""
import json
import math
import os
from pathlib import Path
import queue
import shutil
import sqlite3
import threading
import time

from audio_analysis import Parameters, analyze, identity

MAX_RECORD_BYTES = 64_000


def ram_key(path):
    """Lexical key for scanner-canonical paths; never consults a filesystem."""
    return os.path.normcase(os.path.abspath(os.fspath(path)))


def usable_result(result, file_id=None):
    if not isinstance(result, dict) or result.get('schema_version') != 1:
        return False
    if file_id and any(result.get(field) != value for field, value in file_id.items()):
        return False
    if not isinstance(result.get('path'), str) or not isinstance(result.get('parameters'), dict):
        return False
    if type(result.get('size')) is not int or type(result.get('mtime_ns')) is not int:
        return False
    for field in ('lufs', 'true_peak_dbtp', 'loudness_range', 'duration',
                  'leading_silence', 'trailing_silence'):
        value = result.get(field)
        if type(value) not in (int, float) or not math.isfinite(value): return False
    return result['duration'] > 0 and result['leading_silence'] >= 0 and result['trailing_silence'] >= 0


class AnalysisService:
    def __init__(self, config, database, *, analyzer=analyze, clock=time.monotonic):
        self.config, self.database, self.analyzer, self.clock = config, Path(database), analyzer, clock
        self.parameters = Parameters(config['analysis_silence_db'], config['analysis_minimum_silence'])
        self.available = bool(shutil.which(config['ffmpeg_path']) and shutil.which(config['ffprobe_path']))
        self.jobs = queue.PriorityQueue(maxsize=config['analysis_queue_limit'])
        self.lock, self.cancel = threading.Lock(), threading.Event()
        self.results, self.pending, self.failures = {}, set(), {}
        self.verified = set()  # Validated by a background stat in this process.
        self.dirty = {}
        self.cache_dropped = 0
        self.hits = self.misses = self.completed = 0
        self.active = ''
        self.error = ''
        self._serial = 0
        self._connection = None
        if config['analysis_enabled']:
            self._open()
        self.workers = []
        if config['analysis_enabled'] and self.available:
            for number in range(config['analysis_concurrency']):
                worker = threading.Thread(target=self._work, name=f'radio-analysis-{number}', daemon=True)
                worker.start()
                self.workers.append(worker)

    def _open(self):
        try:
            self.database.parent.mkdir(parents=True, exist_ok=True)
            db = sqlite3.connect(self.database, timeout=.2, check_same_thread=False)
            db.execute('PRAGMA journal_mode=DELETE')
            db.execute('PRAGMA auto_vacuum=INCREMENTAL')
            db.execute('CREATE TABLE IF NOT EXISTS analysis (path TEXT PRIMARY KEY, data TEXT NOT NULL, touched REAL NOT NULL)')
            page_size = db.execute('PRAGMA page_size').fetchone()[0]
            pages = max(3, self.config['analysis_cache_max_bytes'] // page_size)
            actual = db.execute(f'PRAGMA max_page_count={pages}').fetchone()[0]
            if actual > pages:
                self.error = 'Analysis cache already exceeds configured size limit'
            # Only the bounded most recent index enters RAM. Offline drives remain in SQLite.
            rows = db.execute('SELECT path,data FROM analysis ORDER BY touched DESC LIMIT ?',
                              (self.config['analysis_cache_entries'],)).fetchall()
            for path, raw in rows:
                try:
                    result = json.loads(raw)
                    if (usable_result(result) and result['path'] == path
                            and result.get('parameters') == vars(self.parameters)):
                        self.results[path] = result
                except (ValueError, TypeError, KeyError):
                    continue
            self._connection = db
        except (sqlite3.DatabaseError, OSError) as exc:
            self.error = f'Analysis cache unavailable: {type(exc).__name__}'
            try: db.close()
            except (NameError, Exception): pass
            # Preserve bad database bytes for inspection; do not overwrite it.

    def lookup(self, path):
        key = ram_key(path)
        with self.lock:
            value = self.results.get(key)
            if value: self.hits += 1
            else: self.misses += 1
            return dict(value) if value else None

    def lookup_ready(self, path):
        """Playback-safe RAM lookup; disk-loaded entries need scan validation."""
        key = ram_key(path)
        with self.lock:
            value = self.results.get(key) if key in self.verified else None
            return dict(value) if value else None

    def offer(self, path, *, urgent=False):
        if not self.config['analysis_enabled'] or not self.available or self.cancel.is_set(): return False
        if urgent:
            # Current-track offers must avoid filesystem IO on the playback owner.
            key, file_id = ram_key(path), None
        else:
            try: file_id = identity(path, self.parameters)
            except OSError:
                with self.lock:
                    self.verified.discard(ram_key(path))
                return False
            key = file_id['path']
        with self.lock:
            self._prune_failures_locked()
            old = self.results.get(key)
            if file_id and old and all(old.get(field) == value for field, value in file_id.items()):
                self.verified.add(key)
                return False
            if file_id: self.verified.discard(key)
            if key in self.pending: return False
            if file_id and self.failures.get((key, file_id['mtime_ns'], file_id['size']), 0) > self.clock(): return False
            self._serial += 1
            try: self.jobs.put_nowait((0 if urgent else 1, self._serial, str(path), file_id))
            except queue.Full: return False
            self.pending.add(key)
            return True

    def _prune_failures_locked(self):
        now = self.clock()
        for key, expiry in list(self.failures.items()):
            if expiry <= now: self.failures.pop(key, None)
        limit = min(self.config['analysis_cache_entries'],
                    max(1, self.config['analysis_queue_limit'] * 4))
        while len(self.failures) > limit:
            self.failures.pop(next(iter(self.failures)))

    def discover(self, libraries):
        """Called by the existing scan worker, never by the playback coordinator."""
        if not self.config['analysis_enabled'] or not self.available: return
        # Short protected libraries otherwise wait behind an entire music scan.
        for kind in sorted(libraries, key=lambda k: (k != 'required', k == 'music')):
            paths = libraries[kind]
            for path in paths:
                if self.cancel.is_set(): return
                if self.jobs.full():
                    # Still check identities already being used for playback.
                    with self.lock:
                        if ram_key(path) not in self.verified: continue
                self.offer(path)

    def _work(self):
        while not self.cancel.is_set():
            try: _, _, path, file_id = self.jobs.get(timeout=.2)
            except queue.Empty: continue
            key = file_id['path'] if file_id else ram_key(path)
            with self.lock: self.active = Path(path).name
            try:
                if file_id is None:
                    file_id = identity(path, self.parameters)
                    with self.lock:
                        old = self.results.get(key)
                        retry_at = self.failures.get((key, file_id['mtime_ns'], file_id['size']), 0)
                    if old and all(old.get(field) == value for field, value in file_id.items()):
                        with self.lock: self.verified.add(key)
                        continue
                    with self.lock: self.verified.discard(key)
                    if retry_at > self.clock():
                        continue
                result = self.analyzer(path, parameters=self.parameters,
                                       ffmpeg=self.config['ffmpeg_path'], ffprobe=self.config['ffprobe_path'],
                                       cancel=self.cancel, timeout=self.config['analysis_timeout_seconds'])
                if identity(path, self.parameters) != file_id: raise ValueError('File changed during analysis')
                if not usable_result(result, file_id): raise ValueError('Invalid analysis result')
                if len(json.dumps(result, ensure_ascii=False).encode('utf-8')) > MAX_RECORD_BYTES:
                    raise ValueError('Analysis metadata too large')
                with self.lock:
                    self.results[key] = result
                    self.verified.add(key)
                    self.dirty[key] = result
                    self.completed += 1
                    self._cap_ram()
            except (OSError, ValueError, TimeoutError, InterruptedError) as exc:
                with self.lock:
                    self.verified.discard(key)
                    if file_id:
                        self.failures[(key, file_id['mtime_ns'], file_id['size'])] = self.clock() + self.config['analysis_failure_retry_seconds']
                        self._prune_failures_locked()
                    self.error = f'Analysis failed ({type(exc).__name__})'
            finally:
                with self.lock:
                    self.pending.discard(key)
                    self.active = ''
                self.jobs.task_done()

    def _cap_ram(self):
        limit = self.config['analysis_cache_entries']
        while len(self.results) > limit:
            victim = next((k for k in self.results if k not in self.dirty), None)
            if victim is None:
                # Pending writes remain bounded by the configured entry limit.
                victim = next(iter(self.results))
                self.dirty.pop(victim, None)
                self.cache_dropped += 1
            del self.results[victim]
            self.verified.discard(victim)

    def _evict_oldest(self, db):
        count = db.execute('SELECT COUNT(*) FROM analysis').fetchone()[0]
        if count:
            db.execute('DELETE FROM analysis WHERE path IN ('
                       'SELECT path FROM analysis ORDER BY touched LIMIT ?)',
                       (max(1, count // 2),))

    def flush(self, *, force=False):
        if self._connection is None: return
        now = self.clock()
        if not force and now < getattr(self, '_next_flush', 0): return
        with self.lock:
            batch, self.dirty = self.dirty, {}
        if not batch: return
        prepared = []
        for key, value in batch.items():
            try: raw = json.dumps(value, ensure_ascii=False)
            except (TypeError, ValueError):
                self.cache_dropped += 1
                self.error = 'Invalid analysis metadata dropped'
                continue
            if len(raw.encode('utf-8')) > MAX_RECORD_BYTES:
                self.cache_dropped += 1
                self.error = 'Oversized analysis metadata dropped'
            else:
                prepared.append((key, raw, time.time()))
        if not prepared:
            self._next_flush = now + 60
            return
        try:
            db = self._connection
            with db:
                cutoff = time.time() - self.config['analysis_cache_retention_days'] * 86400
                db.execute('DELETE FROM analysis WHERE touched < ?', (cutoff,))
                db.execute('DELETE FROM analysis WHERE path IN (SELECT path FROM analysis ORDER BY touched DESC LIMIT -1 OFFSET ?)',
                           (max(0, self.config['analysis_cache_entries'] - len(prepared)),))
                pages = db.execute('PRAGMA page_count').fetchone()[0]
                free = db.execute('PRAGMA freelist_count').fetchone()[0]
                limit = db.execute('PRAGMA max_page_count').fetchone()[0]
                if pages - free > limit * .75: self._evict_oldest(db)
            insert = 'INSERT OR REPLACE INTO analysis(path,data,touched) VALUES(?,?,?)'
            try:
                with db: db.executemany(insert, prepared)
            except sqlite3.Error as exc:
                if getattr(exc, 'sqlite_errorcode', None) != sqlite3.SQLITE_FULL:
                    raise
                for row in prepared:
                    for attempt in range(2):
                        try:
                            with db: db.execute(insert, row)
                            break
                        except sqlite3.Error as row_error:
                            if getattr(row_error, 'sqlite_errorcode', None) != sqlite3.SQLITE_FULL:
                                raise
                            if attempt == 0:
                                with db: self._evict_oldest(db)
                            else:
                                self.cache_dropped += 1
                                self.error = 'Analysis cache record dropped at storage limit'
            with db:
                db.execute('DELETE FROM analysis WHERE path IN (SELECT path FROM analysis ORDER BY touched DESC LIMIT -1 OFFSET ?)',
                           (self.config['analysis_cache_entries'],))
                db.execute('PRAGMA incremental_vacuum(32)')
            self._next_flush = now + 60
        except (sqlite3.Error, OSError) as exc:
            with self.lock:
                for key, value in batch.items(): self.dirty.setdefault(key, value)
                while len(self.dirty) > self.config['analysis_cache_entries']:
                    self.dirty.pop(next(iter(self.dirty)))
                    self.cache_dropped += 1
            self.error = f'Analysis cache write failed: {type(exc).__name__}'
            self._next_flush = now + 60

    def snapshot(self):
        with self.lock:
            return {'analysis_available': self.available, 'analysis_cached': len(self.results),
                    'analysis_completed': self.completed, 'analysis_pending': len(self.pending),
                    'analysis_failures': len(self.failures), 'analysis_cache_hits': self.hits,
                    'analysis_cache_misses': self.misses, 'analysis_active': self.active,
                    'analysis_cache_dropped': self.cache_dropped,
                    'analysis_error': self.error}

    def close(self):
        self.cancel.set()
        for worker in self.workers: worker.join(timeout=self.config['analysis_timeout_seconds'] + 1)
        self.flush(force=True)
        if self._connection: self._connection.close()
