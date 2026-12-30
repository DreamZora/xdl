"""Separate expansion, plan creation and first diagnosis in resident V1 processes."""
import argparse
from contextlib import ExitStack
import csv
import json
import os
from pathlib import Path
from shutil import copy
from statistics import median
from tempfile import TemporaryDirectory

from ..stage72 import require
from ..stage74 import encoded
from ..stage87counter.__main__ import child, exchange
from .baseline import HERE, vectors

ARMS = ('old', 'repeat', 'chain')
ROUNDS = 101


def sequence(root, n):
    source = (HERE / 'Trial.xdl').read_text()
    fault = source.replace('a +& b', 'a +% b')
    exposed = source.replace('let lane[i]', 'let saved[i] = row[i]\n            let lane[i]')
    path = root / 'Trial.xdl'
    path.write_text(source)
    (root / 'initial').write_bytes(encoded(next(vectors(n))))
    (root / 'changed').write_bytes(encoded(next(vectors(n + 1))))
    base = dict(version=1, top='Trial.xdl', params=dict(N=n))
    changed = base | dict(params=dict(N=n + 1))
    return {name: encoded(req) for name, req in (
        ('fault', base | dict(overlays={str(path): fault})),
        ('repair', base | dict(sim='initial')),
        ('build', changed),
        ('run', changed | dict(sim='changed')),
        ('edit', base | dict(sim='initial')),
        ('exposed', changed | dict(overlays={str(path): exposed})),
        ('restore', base | dict(sim='initial')),
    )}


def checked(proc, n, phase, request):
    raw, metrics = exchange(proc, request, False)
    reply = json.loads(raw)
    if phase == 'fault':
        diag = reply['diagnostic']
        require(not reply['ok'] and diag['code'] == 'E_TYPE' and
                f'expected Uint({8*n+1}), got Uint({8*n})' in diag['message'], diag)
    else:
        rebuilt = phase not in ('run', 'repair')
        require(reply['ok'] and reply['plan_reused'] == (phase == 'repair') and
                bool(reply['rebuilt']) == rebuilt, (phase, reply))
        if phase not in ('build', 'exposed'):
            require(reply['trace'] == [dict(sample=1, before=None, after=dict(q=0, carry=0)),
                                       dict(samples=1, checked=1, engine='interpreter', status='ok')],
                    reply)
    return metrics


def collect(root, old, new, cpu, n):
    os.sched_setaffinity(0, {cpu})
    requests = sequence(root, n)
    with ExitStack() as stack:
        clients = {}
        for arm in ARMS:
            exe = root / arm
            copy(new if arm == 'chain' else old, exe)
            clients[arm] = stack.enter_context(child(root, exe, 1))
            checked(clients[arm], n, 'restore', requests['restore'])
        for i in range(ROUNDS):
            order = ARMS[i % 3:] + ARMS[:i % 3]
            for arm in (order if i % 2 else reversed(order)):
                result = dict(cpu=cpu, bits=8*n, trial=i+1, arm=arm)
                for name, req in requests.items():
                    sample = checked(clients[arm], n, name, req)
                    result[name] = sample['wall']
                    result[name + '_cpu'] = sample['cpu']
                yield result


def report(rows):
    for cpu in sorted({r['cpu'] for r in rows}):
        for bits in (64, 512):
            group = [r for r in rows if r['cpu'] == cpu and r['bits'] == bits]
            arms = [[r for r in group if r['arm'] == name] for name in ARMS]
            for k in list(rows[0])[4:]:
                ms = [median(row[k] for row in arm) / 1000 for arm in arms]
                pairs = list(zip(*arms, strict=True))
                delta = median(c[k] / (a[k]*b[k])**0.5 for a, b, c in pairs)
                noise = median(b[k] / a[k] for a, b, _ in pairs)
                print(cpu, bits, k, *(f'{v:.1f}' for v in ms),
                      f'{100*(delta-1):+.2f}%/{100*(noise-1):+.2f}%')


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    for arg in ('old', 'new', 'out'):
        cli.add_argument(arg, type=Path)
    args = cli.parse_args()
    cpus = sorted(os.sched_getaffinity(0))
    require(len(cpus) == 2, 'pin to two cores')
    records = []
    for cpu in cpus:
        for count in (8, 64):
            with TemporaryDirectory() as tmp:
                records.extend(collect(Path(tmp), args.old, args.new, cpu, count))
    with args.out.open('x') as fp:
        writer = csv.DictWriter(fp, records[0].keys(), lineterminator='\n')
        writer.writeheader()
        writer.writerows(records)
    report(records)
