"""Pair hot hits and same-content rows with one whitespace change in the same process."""
import argparse
import csv
from itertools import permutations
import os
from pathlib import Path
from shutil import copy
from statistics import median
from tempfile import TemporaryDirectory

from ..stage72 import require
from ..stage87counter.__main__ import child, exchange
from ..stage111.__main__ import peak
from ..stage143perf.__main__ import vectors as mac
from ..stage147compile.__main__ import ROUNDS, cases, fixtures


def workloads():
    yield from cases()
    for width in (64, 512):
        source, params = 'stage143perf/accumulate.xum', dict(W=width)
        rows = list(mac(width, 'events'))
        yield f'events{width}', source, params, 'events', rows
        yield f'short{width}', source, params, 'sim', list(mac(width, 'sim'))[:8]


def paired(root, name, exe, jobs, alternate, all_pages):
    # The first request is cold. The next two execute on the same plan,
    # one with identical file contents and one forcing fresh decoding.
    path = root / (name + '.jsonl')
    text = path.read_bytes()
    order = ('miss', 'hit') if alternate else ('hit', 'miss')
    times = {}
    with child(root, exe, 0) as proc:
        for phase in ('first', *order):
            if phase == 'miss':
                # Change the bytes, not the data or the supplied path.
                replacement = b''.join(b' ' + line for line in text.splitlines(keepends=True)) if all_pages else b' ' + text
                path.write_bytes(replacement)
            data, expected = jobs['orc', 'first' if phase == 'first' else 'hot']
            actual, stats = exchange(proc, data, False)
            require(actual == expected, (name, phase, actual[:200]))
            times[phase] = stats['wall']
            times[phase + '_cpu'] = stats['cpu']
            times[phase + '_wait'] = stats['wait']
        times['peak_kib'] = peak(proc)
    path.write_bytes(text)
    return times


def collect(root, old, new, cpus, all_pages):
    trials = {name: fixtures(root, name, *spec) for name, *spec in workloads()}
    for arm, exe in [('a', old), ('b', new), ('r', old)]:
        copy(exe, root / arm)
    schedules = list(permutations('abr'))
    for window, cpu in enumerate(cpus):
        os.sched_setaffinity(0, {cpu})
        for index in range(ROUNDS):
            for name in trials if index % 2 else reversed(trials):
                for arm in schedules[(window + index) % len(schedules)]:
                    swap = bool((index + window) % 2)
                    times = paired(root, name, root / arm, trials[name], swap, all_pages)
                    yield dict(cpu=cpu, trial=index+1, name=name, build=arm,
                               miss_first=int(swap), all_pages=int(all_pages), **times)


def report(records):
    for cpu in sorted({r['cpu'] for r in records}):
        for name in sorted({r['name'] for r in records}):
            group = [[r for r in records if r['cpu'] == cpu and r['name'] == name and r['build'] == key]
                     for key in 'abr']
            require(all(len(g) == ROUNDS for g in group), (cpu, name))
            print(cpu, name, 'old / new / repeat, change %, noise %')
            for key in ['first', 'hit', 'miss', 'hit_cpu', 'peak_kib']:
                a, b, r = [[int(row[key]) for row in g] for g in group]
                change = median(y / (x*z)**0.5 for x, y, z in zip(a, b, r, strict=True))
                noise = median(z/x for x, z in zip(a, r, strict=True))
                unit = 1 if key == 'peak_kib' else 1e6
                print(key, *(f'{median(v)/unit:.4f}' for v in (a, b, r)),
                      f'{100*(change-1):+.2f} {100*(noise-1):+.2f}')
                if key != 'peak_kib':
                    print(key, 'P95', *(f'{max(v)/unit:.4f}' for v in (a, b, r)))


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('out', type=Path)
    p.add_argument('--run', nargs=2, type=Path, metavar=('OLD', 'NEW'))
    p.add_argument('--all-pages', action='store_true', help='change every row instead of the first')
    args = p.parse_args()
    if args.run:
        cpus = sorted(os.sched_getaffinity(0))
        require(len(cpus) == 2, 'use taskset -c with two separate physical cores')
        with TemporaryDirectory() as tmp:
            records = list(collect(Path(tmp), *args.run, cpus, args.all_pages))
        with args.out.open('x') as fp:
            writer = csv.DictWriter(fp, list(records[0]), lineterminator='\n')
            writer.writeheader()
            writer.writerows(records)
    else:
        with args.out.open() as fp:
            records = list(csv.DictReader(fp))
    report(records)
