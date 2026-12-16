"""Category shuffle and music/advert rotation; owned by the playback thread."""
import random
from configuration import FOLDERS
from library import roots, scan_folders


class Rotation:
    def __init__(self, config, libraries=None, settings=None, history=None):
        self.config = config
        self.libraries = libraries
        self.settings = settings
        self.history = history
        self.profile = None
        self.kind = 'music'
        self.remaining = 0
        self.used = {k: set() for k in FOLDERS}
        self.last = {k: None for k in FOLDERS}
        self.counts = {k: 0 for k in FOLDERS}

    def snapshot(self):
        libraries = (self.libraries.snapshot() if self.libraries is not None else
                     {k: scan_folders(roots(self.config, k), recursive=self.config.get('recursive_scan', True)).files for k in FOLDERS})
        self.counts = {k: len(v) for k, v in libraries.items()}
        return libraries

    def choose(self, kind, libraries=None, *, eligible=None):
        files = (self.snapshot() if libraries is None else libraries)[kind]
        self.used[kind].intersection_update(files)
        if eligible:
            files = [path for path in files if eligible(path)]
            if not files:
                return None
        candidates = [p for p in files if p not in self.used[kind]]
        if not candidates:
            self.used[kind].clear()
            candidates = list(files)
        if len(candidates) > 1 and self.last[kind] in candidates:
            candidates.remove(self.last[kind])
        if (self.history and self.settings and self.settings.values['repeat_avoidance']
                and kind in ('music', 'advert')):
            recent = set(self.history.recent)
            fresh = [p for p in candidates if str(p) not in recent]
            if fresh: candidates = fresh
        if not candidates:
            return None
        chosen = random.choice(candidates)
        self.used[kind].add(chosen)
        self.last[kind] = chosen
        return chosen

    def next(self, advert_ok=None):
        libraries = self.snapshot()
        if self.settings:
            values = self.settings.values
            ratios = {k: [values[k + '_min'], values[k + '_max']] if values[k + '_enabled'] else [0, 0] for k in ('music', 'advert')}
        else:
            ratios = {k: self.config[k + '_per_cycle'] for k in ('music', 'advert')}
        profile = tuple(tuple(ratios[k]) for k in ('music', 'advert'))
        if self.profile != profile:
            self.remaining = 0
            self.profile = profile
        for _ in range(2):
            k = self.kind
            minimum, maximum = ratios[k]
            self.remaining = min(self.remaining, maximum)
            if self.remaining <= 0:
                self.remaining = random.randint(minimum, maximum)
            files = libraries[k]
            if files and self.remaining > 0:
                chosen = self.choose(k, libraries, eligible=advert_ok if k == 'advert' else None)
                if chosen is None:
                    self.remaining = 0
                    self.kind = 'music'
                    continue
                self.remaining -= 1
                if self.remaining == 0:
                    self.kind = 'advert' if k == 'music' else 'music'
                return k, chosen
            self.remaining = 0
            self.kind = 'advert' if k == 'music' else 'music'
        return None
