"""Schedule service dates in absolute ticks instead of mirroring the DUT counters."""
from dataclasses import dataclass
import json
from pathlib import Path
from random import Random
import subprocess

HERE = Path(__file__).resolve().parent


@dataclass(frozen=True)
class Job:
    immediate: int
    code: int
    available: int
    origin: int


class Desk:
    def __init__(self, corrupt=None):
        self.jobs = []
        self.completed = False
        self.corrupt = corrupt
        self.now = 0

    def face(self, p):
        candidates = [job for job in self.jobs if job.available <= self.now]
        first = max(candidates, key=lambda job: job.immediate, default=None)
        free = (not p['clear'] and not candidates and
                not any(job.immediate == p['urgent'] for job in self.jobs))
        tag = first.code if first else 0
        done = not p['clear'] and first and p['grant'] and p['receipt'] == tag
        flip = self.completed and first and (
            (self.corrupt == 'late' and not first.immediate) or
            (self.corrupt == 'rare' and tag == 29))
        pins = dict(available=int(free), shown=int(bool(first)), ticket=tag,
                    retired=int(bool(done)), result=tag ^ int(bool(flip)), served=int(self.completed))
        return first, pins

    def cycle(self, p, source):
        first, before = self.face(p)
        if p['rst'] or p['clear']:
            self.jobs.clear()
            self.completed = False
        elif before['retired']:
            self.jobs.remove(first)
            self.completed = True
        elif p['send_job'] and before['available']:
            due = self.now + (1 if p['urgent'] else 4)
            self.jobs.append(Job(p['urgent'], p['code'], due, source))
        start = bool(self.now)
        self.now += 1
        return before if start else None, self.face(p)[1]


def pulses():
    yield dict(rst=1)
    for _ in range(6):
        yield {}
    yield dict(send_job=1, code=3)
    yield dict(send_job=1, urgent=1, code=18)
    yield dict(grant=0)
    yield {}
    yield {}
    yield dict(send_job=1, code=7)
    yield dict(send_job=1, urgent=1, code=7)
    yield dict(clear=1)
    yield dict(send_job=1, code=8)
    yield dict(rst=1)
    yield dict(send_job=1, code=17)
    yield dict(send_job=1, urgent=1, code=17)
    for _ in range(3):
        yield {}


def driven():
    rng = Random(146)
    yield from pulses()
    for _ in range(256):
        yield dict(send_job=rng.randrange(2), urgent=rng.randrange(2),
                   grant=rng.randrange(2), code=rng.randrange(1, 32))
    for _ in range(8):
        yield {}


def rows():
    model = Desk()
    previous = 0
    for i, overlay in enumerate(driven(), 1):
        p = dict(rst=0, clear=0, send_job=0, urgent=0, code=0, grant=1, receipt=previous) | overlay
        before, after = model.cycle(p, i)
        previous = after['ticket']
        row = dict(inputs=p, expect=after)
        if before is not None:
            row['before'] = before
        yield row


def baseline(compiler, engine):
    expected = list(rows())
    result = subprocess.run([compiler, HERE / 'desk.xum', '--sim', '-', '--engine', engine],
                            text=True, input=''.join(json.dumps(row) + '\n' for row in expected),
                            capture_output=True, timeout=60)
    if result.returncode:
        raise ValueError(result.stderr[:512])
    actual = [json.loads(s) for s in result.stdout.splitlines()]
    summary = actual.pop()
    if summary != dict(status='ok', engine=engine, checked=len(expected), samples=len(expected)):
        raise ValueError(summary)
    for i, (ref, got) in enumerate(zip(expected, actual, strict=True), 1):
        if ref['expect'] != got['after'] or ref.get('before') != got['before']:
            raise ValueError((i, ref, got))
    return summary


if __name__ == '__main__':
    import sys
    for mode in ('interpreter', 'orc'):
        print(baseline(sys.argv[1], mode))
