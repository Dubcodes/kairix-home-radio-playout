"""Bounded folder indexes. Only one daemon worker can touch slow filesystem IO."""
from dataclasses import dataclass
import os
from pathlib import Path
import threading
import time

from configuration import FOLDERS

EXTENSIONS = {'.mp3', '.wav', '.flac', '.ogg', '.m4a', '.aac', '.wma', '.opus'}


@dataclass(frozen=True)
class ScanResult:
    files: tuple
    complete: bool
    diagnostics: tuple


def scan_folders(folders, *, recursive=True, max_entries=10000, seconds=5):
    """Bound total visited entries and elapsed work; never follow a directory twice.

    OS filesystem calls themselves cannot be interrupted portably. Call from the
    background index for playback; an indefinitely blocked drive consumes at most
    this single daemon worker, while the owner continues using its last index.
    """
    if isinstance(folders, (str, Path)):
        folders = [folders]
    files, visited, pending, diagnostics = {}, set(), [], []
    complete = True
    deadline = time.monotonic() + seconds

    def issue(message):
        nonlocal complete
        complete = False
        if len(diagnostics) < 10:
            diagnostics.append(message)

    for folder in folders:
        if not str(folder).strip():
            issue('Ignored empty folder path')
            continue
        if len(pending) >= max_entries:
            issue('Library root limit reached')
            break
        pending.append(Path(folder))
    inspected = 0
    while pending:
        if inspected >= max_entries or time.monotonic() >= deadline:
            issue('Library scan budget reached; retaining available index')
            break
        folder = pending.pop()
        try:
            identity = os.path.normcase(os.path.realpath(folder))
            if identity in visited:
                continue
            visited.add(identity)
            inspected += 1
            with os.scandir(folder) as entries:
                for entry in entries:
                    if inspected >= max_entries or time.monotonic() >= deadline:
                        issue('Library scan budget reached; retaining available index')
                        pending.clear()
                        break
                    inspected += 1
                    try:
                        if entry.is_dir():
                            if recursive and len(pending) < max_entries:
                                pending.append(Path(entry.path))
                        elif Path(entry.name).suffix.lower() in EXTENSIONS and entry.is_file():
                            canonical = os.path.realpath(entry.path)
                            files.setdefault(os.path.normcase(canonical), Path(canonical))
                    except OSError as exc:
                        issue(f'Cannot inspect library entry: {exc}')
        except OSError as exc:
            issue(f'Cannot scan library folder: {exc}')
    return ScanResult(tuple(sorted(files.values())), complete, tuple(diagnostics))


def roots(config, kind):
    return config.get(kind + '_folders', [config[kind + '_folder']]
                      if kind + '_folder' in config else [])


def scan(folder):
    """Compatibility helper for callers of the original radio.scan."""
    return list(scan_folders(folder).files)


class LibraryIndex:
    def __init__(self, config):
        self.config = config
        self._lock = threading.Lock()
        self._files = {kind: () for kind in FOLDERS}
        self._diagnostics = ()
        self._stop = threading.Event()
        self._worker = threading.Thread(target=self._run, daemon=True, name='radio-library')
        self._worker.start()

    def snapshot(self):
        with self._lock:
            return dict(self._files)

    @property
    def diagnostics(self):
        with self._lock:
            return self._diagnostics

    def refresh(self):
        """Worker-only refresh; swap each category without blocking readers on IO."""
        diagnostics = []
        for kind in FOLDERS:
            if self._stop.is_set():
                return
            result = scan_folders(roots(self.config, kind),
                                  recursive=self.config.get('recursive_scan', True),
                                  max_entries=self.config.get('library_max_entries', 10000),
                                  seconds=self.config.get('library_scan_seconds', 5))
            with self._lock:
                files = result.files
                if not result.complete:
                    # Preserve offline paths until a complete refresh proves removal.
                    files = tuple(dict.fromkeys(files + self._files[kind]))
                self._files[kind] = files[:self.config.get('library_max_entries', 10000)]
            diagnostics.extend(f'{kind}: {message}' for message in result.diagnostics)
        with self._lock:
            self._diagnostics = tuple(diagnostics)

    def _run(self):
        while not self._stop.is_set():
            try:
                self.refresh()
            except Exception as exc:
                # A malformed/unavailable filesystem must not kill all refreshes.
                with self._lock:
                    self._diagnostics = (f'Library refresh failed: {type(exc).__name__}',)
            self._stop.wait(self.config.get('library_refresh_seconds', 30))

    def close(self):
        self._stop.set()
        self._worker.join(timeout=.2)
