"""Small atomic JSON records; no timers or background disk writers."""
import json
import os
from pathlib import Path
import shutil


def read_json(path):
    with Path(path).open('r', encoding='utf-8-sig') as stream:
        text = stream.read(1_048_577)
    if len(text) > 1_048_576:
        raise ValueError('JSON record exceeds 1 MiB')
    return json.loads(text)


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
