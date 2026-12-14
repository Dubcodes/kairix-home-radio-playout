"""Small atomic JSON records and one bounded ordinary-persistence worker."""
import json
import os
from pathlib import Path
import shutil
import threading


class PeriodicWriter:
    """Only ordinary debounced/batched writes; required completion stays urgent."""
    def __init__(self, *stores):
        self.stores = tuple(store for store in stores if store is not None)
        self.stop = threading.Event()
        self.error = ''
        self.thread = threading.Thread(target=self._run, daemon=True, name='radio-persistence')
        self.thread.start()

    def _run(self):
        while not self.stop.wait(.25):
            for store in self.stores:
                try: store.flush()
                except Exception as exc:
                    self.error = f'Persistence worker error: {type(exc).__name__}'

    def close(self, timeout=2):
        self.stop.set()
        self.thread.join(timeout=timeout)
        return not self.thread.is_alive()


def read_json(path):
    with Path(path).open('r', encoding='utf-8-sig') as stream:
        text = stream.read(1_048_577)
    if len(text) > 1_048_576:
        raise ValueError('JSON record exceeds 1 MiB')
    def invalid_constant(value):
        raise ValueError('Non-finite JSON constant')
    try:
        data = json.loads(text, parse_constant=invalid_constant)
    except RecursionError:
        raise ValueError('JSON record nesting is too deep') from None
    pending = [(data, 0)]
    while pending:
        value, depth = pending.pop()
        if depth > 64:
            raise ValueError('JSON record nesting is too deep')
        children = value.values() if isinstance(value, dict) else value if isinstance(value, list) else ()
        pending.extend((child, depth + 1) for child in children)
    return data


def atomic_json(path, data, *, backup=False):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + '.tmp')
    try:
        with temp.open('w', encoding='utf-8') as stream:
            json.dump(data, stream, indent=2, ensure_ascii=False, allow_nan=False)
            stream.write('\n')
            stream.flush()
            os.fsync(stream.fileno())
        if backup and path.exists():
            shutil.copyfile(path, path.with_name(path.name + '.bak'))
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)
