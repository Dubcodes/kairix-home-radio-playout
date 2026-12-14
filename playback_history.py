"""RAM-first, bounded playback event history. The controller owns this object."""
from collections import deque
import csv
import json
from pathlib import Path
import sqlite3
import time


FIELDS = ('started_utc', 'ended_utc', 'category', 'path', 'title', 'artist',
          'duration', 'outcome', 'reason', 'gain_db')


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
        self.current = None
        self.next_flush = clock() + 60
        self.error = ''
        self.db = None
        if self.path:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                self.db = sqlite3.connect(self.path, timeout=.2)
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
        self.pending.append(event)
        if outcome == 'complete' and event['category'] in ('music', 'advert'):
            self.recent.append(event['path'])

    def record_event(self, category, path, outcome, reason=''):
        now = self.wall()
        self.pending.append(dict(started_utc=now, ended_utc=now,
                                 category=category, path=str(path), title='',
                                 artist='', duration=None, outcome=outcome,
                                 reason=reason, gain_db=0))

    def flush(self, *, force=False):
        if not force and self.clock() < self.next_flush: return
        self.next_flush = self.clock() + 60
        if not self.db or not self.pending: return
        batch = list(self.pending)
        try:
            with self.db:
                self.db.executemany(
                    'INSERT INTO events (' + ','.join(FIELDS) + ') VALUES ('
                    + ','.join('?' for _ in FIELDS) + ')',
                    [[event[key] for key in FIELDS] for event in batch])
                self.db.execute('DELETE FROM events WHERE ended_utc < ?',
                                (self.wall() - self.retention_days * 86400,))
                self.db.execute('DELETE FROM events WHERE id IN ('
                                'SELECT id FROM events ORDER BY id DESC LIMIT -1 OFFSET ?)',
                                (self.max_entries,))
                self.db.execute('PRAGMA incremental_vacuum(32)')
            for _ in batch: self.pending.popleft()
            self.error = ''
        except (sqlite3.Error, OSError) as exc:
            self.error = f'History write failed: {type(exc).__name__}'

    def export(self, destination):
        """Explicit offline CSV export; not called by the playback loop."""
        if not self.db: raise RuntimeError('History database unavailable')
        destination = Path(destination)
        with destination.open('w', newline='', encoding='utf-8') as stream:
            writer = csv.writer(stream)
            writer.writerow(FIELDS)
            writer.writerows(self.db.execute('SELECT ' + ','.join(FIELDS)
                                           + ' FROM events ORDER BY id'))

    def snapshot(self):
        return {'history_pending': len(self.pending), 'history_error': self.error}

    def close(self):
        self.finish('interrupted', 'shutdown')
        self.flush(force=True)
        if self.db: self.db.close()
