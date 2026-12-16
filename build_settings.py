"""Refresh the schema embedded in the self-contained Settings.html editor."""
import json
from pathlib import Path
import re

from configuration import DEFAULTS, INTEGER_FIELDS, NUMERIC_RANGES, SCHEMA_VERSION
from operational import SCHEMA


def schema():
    return {'version': SCHEMA_VERSION, 'defaults': DEFAULTS,
            'operational': {key: {'default': spec[0], 'min': spec[1],
                                  'max': spec[2], 'label': spec[3]}
                            for key, spec in SCHEMA.items()},
            'ranges': {key: list(bounds) for key, bounds in NUMERIC_RANGES.items()},
            'integer_fields': sorted(INTEGER_FIELDS),
            'operational_integer_fields': sorted(key for key, spec in SCHEMA.items()
                                                 if type(spec[0]) is int)}


def build(path=Path(__file__).with_name('Settings.html')):
    text = path.read_text(encoding='utf-8')
    data = json.dumps(schema(), ensure_ascii=False, separators=(',', ':')).replace('<', '\\u003c')
    updated, count = re.subn(r'(<script id="schema" type="application/json">).*?(</script>)',
                             lambda match: match[1] + data + match[2], text, flags=re.S)
    if count != 1: raise ValueError('Missing embedded schema marker')
    path.write_text(updated, encoding='utf-8')


if __name__ == '__main__': build()
