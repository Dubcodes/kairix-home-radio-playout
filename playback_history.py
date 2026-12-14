"""RAM-first, bounded playback event history. The controller owns this object."""
from collections import deque
from contextlib import closing
import csv
import json
from pathlib import Path
import sqlite3
import threading
import time


FIELDS = ('started_utc', 'ended_utc', 'category', 'path', 'title', 'artist',
          'duration', 'outcome', 'reason', 'gain_db')
MAX_EVENT_BYTES = 16_384


def csv_cell(value):
    """Prevent spreadsheet execution of untrusted tags and filenames."""
    if isinstance(value, str) and value.lstrip().startswith(('=', '+', '-', '@')):
        return "'" + value
    return value


def export_database(source, destination):
    """Read existing history without creating or modifying its SQLite file."""
    source, destination = Path(source).resolve(), Path(destination).resolve()
    if source == destination:
        raise ValueError('History export destination must differ from the database')
    if not source.is_file():
        raise FileNotFoundError(source)
    with closing(sqlite3.connect(source.as_uri() + '?mode=ro', uri=True, timeout=.2)) as db:
        db.execute('PRAGMA query_only=ON')
        with destination.open('w', newline='', encoding='utf-8') as stream:
            writer = csv.writer(stream)
            writer.writerow(FIELDS)
            writer.writerows(tuple(csv_cell(value) for value in row)
                             for row in db.execute('SELECT ' + ','.join(FIELDS)
                                                   + ' FROM events ORDER BY id'))


class PlaybackHistory:
    def __init__(self, path, *, max_entries=10000, retention_days=30,
                 recent_limit=100, max_bytes=50_000_000,
                 clock=time.monotonic, wall=time.time):
        self.path = Path(path) if path else None
        self.max_entries, self.retention_days = max_entries, retention_days
        self.max_bytes = max_bytes
        self.clock, self.wall = clock, wall
        self.recent = deque(maxlen=recent_limit)
        self.pending = deque(maxlen=max_entries)
        self.lock = threading.Lock()
        self.dropped = 0
        self.current = None
        self.next_flush = clock() + 60
        self.error = ''
        self.db = None
        if self.path:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                self.db = sqlite3.connect(self.path, timeout=.2, check_same_thread=False)
                self.db.execute('PRAGMA journal_mode=DELETE')
                self.db.execute('PRAGMA auto_vacuum=INCREMENTAL')
                self.db.execute('CREATE TABLE IF NOT EXISTS events ('
                                'id INTEGER PRIMARY KEY, started_utc REAL, ended_utc REAL, '
                                'category TEXT, path TEXT, title TEXT, artist TEXT, '
                                'duration REAL, outcome TEXT, reason TEXT, gain_db REAL)')
                page_size = self.db.execute('PRAGMA page_size').fetchone()[0]
                pages = max(3, max_bytes // page_size)
                actual = self.db.execute(f'PRAGMA max_page_count={pages}').fetchone()[0]
                if actual > pages:
                    self.error = 'History database already exceeds configured size limit'
                for (path_value,) in self.db.execute(
                        'SELECT path FROM events WHERE category IN ("music", "advert") '
                        'AND outcome="complete" ORDER BY id DESC LIMIT ?', (recent_limit,)):
                    self.recent.appendleft(path_value)
            except (sqlite3.Error, OSError) as exc:
                self.error = f'History unavailable: {type(exc).__name__}'
                if self.db: self.db.close()
                self.db = None

    def start(self, category, path, *, title='', artist='', duration=None, gain_db=0):
        self.current = dict(started_utc=self.wall(), ended_utc=None,
                            category=category, path=str(path), title=title,
                            artist=artist, duration=duration, outcome='',
                            reason='', gain_db=gain_db)

    def finish(self, outcome, reason=''):
        if self.current is None: return
        event = self.current
        self.current = None
        event.update(ended_utc=self.wall(), outcome=outcome, reason=reason)
        self._queue(event)
        if outcome == 'complete' and event['category'] in ('music', 'advert'):
            self.recent.append(event['path'])

    def record_event(self, category, path, outcome, reason=''):
        now = self.wall()
        self._queue(dict(started_utc=now, ended_utc=now,
                         category=category, path=str(path), title='',
                         artist='', duration=None, outcome=outcome,
                         reason=reason, gain_db=0))

    def _queue(self, event):
        size = sum(len(str(event[key]).encode('utf-8')) for key in FIELDS)
        with self.lock:
            if size > MAX_EVENT_BYTES:
                self.dropped += 1
                self.error = 'Oversized history event dropped'
                return
            if len(self.pending) == self.pending.maxlen:
                self.dropped += 1
                self.error = 'History queue full; oldest event dropped'
            self.pending.append(event)

    def _evict_oldest(self):
        count = self.db.execute('SELECT COUNT(*) FROM events').fetchone()[0]
        if count:
            self.db.execute('DELETE FROM events WHERE id IN ('
                            'SELECT id FROM events ORDER BY id LIMIT ?)',
                            (max(1, count // 2),))

    def flush(self, *, force=False):
        if not force and self.clock() < self.next_flush: return
        self.next_flush = self.clock() + 60
        if not self.db: return
        with self.lock:
            if not self.pending: return
            batch = list(self.pending)
            self.pending.clear()
        insert = ('INSERT INTO events (' + ','.join(FIELDS) + ') VALUES ('
                  + ','.join('?' for _ in FIELDS) + ')')
        try:
            with self.db:
                self.db.execute('DELETE FROM events WHERE ended_utc < ?',
                                (self.wall() - self.retention_days * 86400,))
                pages = self.db.execute('PRAGMA page_count').fetchone()[0]
                free = self.db.execute('PRAGMA freelist_count').fetchone()[0]
                limit = self.db.execute('PRAGMA max_page_count').fetchone()[0]
                if pages - free > limit * .75:
                    self._evict_oldest()
            try:
                with self.db:
                    self.db.executemany(insert, [[event[key] for key in FIELDS] for event in batch])
            except sqlite3.Error as exc:
                if getattr(exc, 'sqlite_errorcode', None) != sqlite3.SQLITE_FULL:
                    raise
                # A full bulk transaction rolls back. Retry records individually,
                # reclaiming old rows before each retry; one bad row cannot poison
                # every future batch.
                for event in batch:
                    row = [event[key] for key in FIELDS]
                    for attempt in range(2):
                        try:
                            with self.db: self.db.execute(insert, row)
                            break
                        except sqlite3.Error as row_error:
                            if getattr(row_error, 'sqlite_errorcode', None) != sqlite3.SQLITE_FULL:
                                raise
                            if attempt == 0:
                                with self.db: self._evict_oldest()
                            else:
                                self.dropped += 1
                                self.error = 'History record dropped at storage limit'
            with self.db:
                self.db.execute('DELETE FROM events WHERE id IN ('
                                'SELECT id FROM events ORDER BY id DESC LIMIT -1 OFFSET ?)',
                                (self.max_entries,))
                self.db.execute('PRAGMA incremental_vacuum(32)')
            if not self.dropped: self.error = ''
        except (sqlite3.Error, OSError) as exc:
            with self.lock:
                newer = list(self.pending)
                self.pending.clear()
                for event in batch + newer:
                    if len(self.pending) == self.pending.maxlen:
                        self.dropped += 1
                    self.pending.append(event)
            self.error = f'History write failed: {type(exc).__name__}'

    def export(self, destination):
        """Explicit offline CSV export; not called by the playback loop."""
        if not self.path: raise RuntimeError('History database unavailable')
        export_database(self.path, destination)

    def snapshot(self):
        with self.lock:
            return {'history_pending': len(self.pending), 'history_dropped': self.dropped,
                    'history_error': self.error}

    def close(self):
        self.finish('interrupted', 'shutdown')
        self.flush(force=True)
        if self.db: self.db.close()
