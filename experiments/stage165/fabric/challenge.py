"""Compile-legal mistakes targeting gaps in the short public plan."""
from pathlib import Path
from shutil import copy
from tempfile import TemporaryDirectory

from .oracle import HERE, require, score


MUTATIONS = {
    'feature': {
        'schedule.xum': ('high_class != 0 ? high_class', 'urgent != 0 ? high_class'),
    },
    'fix': {
        'tally.xum': ('(n ? one : 0) +% (e ? one : 0)',
                      'n & e ? one +% one : (n | e) & !s ? one : 0'),
    },
    'refactor': {
        'outbox.xum': ('full ? held : 0', 'held'),
        'endpoint.xum': ('drive word = slice(slot.parcel, W - 1, 0)',
                         'drive word = slot.live ? slice(slot.parcel, W - 1, 0) : 0'),
    },
}


def counterexample(work, exe, task):
    for name, (old, new) in MUTATIONS[task].items():
        file = work/('ref-'+name)
        text = file.read_text()
        require(text.count(old) == 1, name)
        file.write_text(text.replace(old, new))
    with TemporaryDirectory() as directory:
        draft = Path(directory)
        for path in (HERE/'project').glob('*.xum'):
            overlay = work/('ref-'+path.name)
            copy(overlay if overlay.exists() else work/path.name, draft/path.name)
        try:
            score(exe, task, draft)
        except AssertionError as exc:
            top, message = exc.args[0]
            require('E_MISMATCH' in message, message)
            return {'top': top, 'mismatch': message.split('E_MISMATCH: ')[1].split(' inputs=')[0]}
    raise AssertionError(('hidden mutation survived', task))
