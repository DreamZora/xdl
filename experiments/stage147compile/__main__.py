"""Isolate compiler changes: one-process runs, V1 replays and already-packed batches."""
import argparse
import csv
from itertools import permutations
from math import ceil
import os
from pathlib import Path
from shutil import copy, copyfile
from statistics import median
import subprocess
from tempfile import TemporaryDirectory
import json

from ..stage7d.engine_errors import complete, lines, observations
from ..stage72 import require
from ..stage74 import encoded
from ..stage141ram.measure import sample
from ..stage143memory.__main__ import values
from ..stage143memory.oracle import snapshot
from ..stage143perf.__main__ import vectors as mac
from ..stage144.baseline import vectors as masked

HERE = Path(__file__).resolve().parent.parent
ROUNDS = 12


def cases():
    for width in [64, 512]:
        yield f'mac{width}', 'stage143perf/accumulate.xum', dict(W=width), 'sim', list(mac(width, 'sim'))
    yield 'mask', 'stage144/Trial.xum', dict(N=64), 'sim', list(masked(64))
    yield 'dual', 'stage143memory/snapshot.xum', {}, 'events', [
        dict(inputs=pins, expect=values(bits)) for pins, bits in snapshot()]


def fixtures(root, name, source, params, mode, rows):
    top = Path(source).name
    copyfile(HERE / source, root / top)
    stimulus = f'{name}.jsonl'
    (root / stimulus).write_bytes(lines(rows))
    (root / f'{name}.json').write_bytes(encoded(dict(sources=[top], params=params)))
    cmd = [top, '--engine', 'orc', '--' + mode, stimulus, '--batch-size', '257']
    for key, value in params.items():
        cmd.extend(['-P', f'{key}={value}'])
    trace = complete(observations(rows, mode), 'orc', mode)
    jobs = {('orc', 'cli'): (cmd, trace)}
    req = encoded(dict(version=1, top=top, params=params, engine='orc') | {mode: stimulus})
    symbol = Path(top).stem
    for phase in ['first', 'hot']:
        hit = phase == 'hot'
        fields = dict(version=1, top=symbol, ok=True, artifacts={}, timing_rebound=not hit,
                      plan_reused=hit, reused=[symbol] if hit else [], rebuilt=[] if hit else [symbol])
        want = encoded(fields)[:-2] + b',"trace":[' + trace[:-1].replace(b'\n', b',') + b']}\n'
        jobs['orc', phase] = req, want
    return jobs


def probe(root, exe, name, expected):
    run = subprocess.run([exe, f'{name}.json', f'{name}.jsonl', 'orc', '2'],
                         cwd=root, timeout=60, capture_output=True, check=True)
    require(run.stdout == expected * 2, name)
    d = json.loads(run.stderr)
    first, hot = d['runs']
    require(d['engine'] == 'orc' and not d['instrumented'] and
            not first['reused'] and hot['reused'] and d['object_bytes'] > 0, d)
    return dict(init=first['init_ns'], lower=d['lower_ns'], parse=d['parse_ns'],
                optimize=d['optimize_ns'], compile=d['compile_ns'], prepare=d['prepare_ns'],
                kernel=hot['kernel_ns'], convert=hot['convert_ns'], object_bytes=d['object_bytes'])


def collect(root, old, new, cpus, dual_tail=False):
    workloads = {name: fixtures(root, name, src, params, mode, rows)
                 for name, src, params, mode, rows in cases() if not dual_tail or name == "dual"}
    for label, build in [('a', old), ('b', new), ('r', old)]:
        copy(build / 'xumi', root / label)
        copy(build / 'examples/engine_reuse', root / (label + '-probe'))
    schedules = list(permutations('abr'))
    for window, cpu in enumerate(cpus):
        os.sched_setaffinity(0, {cpu})
        for i in range(102 if dual_tail else ROUNDS):
            order = tuple(workloads)
            if (window + i) % 2:
                order = order[::-1]
            for name in order:
                jobs = workloads[name]
                for label in schedules[(i + window) % len(schedules)]:
                    stats = sample(root, root / label, 'orc', jobs)
                    timing = {key: stats[key]['wall'] for key in ['cli', 'first', 'hot']}
                    extra = {} if name == 'dual' else probe(root, root / (label + '-probe'), name,
                                                             jobs['orc', 'cli'][1])
                    yield dict(cpu=cpu, trial=i + 1, name=name, build=label, **timing,
                               hot_cpu=stats['hot']['cpu'], peak_kib=stats['peak_kib'], **extra)


def report(records):
    dual_tail = {r["name"] for r in records} == {"dual"}
    n = 102 if dual_tail else ROUNDS
    for cpu in sorted({r['cpu'] for r in records}):
        for name in (('dual',) if dual_tail else ('mac64', 'mac512', 'mask', 'dual')):
            groups = [[r for r in records if (r['cpu'], r['name'], r['build']) == (cpu, name, arm)]
                      for arm in 'abr']
            require(all(len(g) == n for g in groups), name)
            print(cpu, name, 'old / new / repeat, paired change vs repeat, %')
            for key in ('cli', 'first', 'hot', 'hot_cpu', 'peak_kib', 'init', 'optimize', 'compile',
                        'kernel', 'object_bytes'):
                if not groups[0][0].get(key):
                    continue
                a, b, r = ([int(row[key]) for row in g] for g in groups)
                ratio = median(v / (u * w)**0.5 for u, v, w in zip(a, b, r, strict=True))
                noise = median(w / u for u, w in zip(a, r, strict=True))
                unit = 1 if key in ('peak_kib', 'object_bytes') else 1e6
                print(key, *(f'{median(v)/unit:.5f}' for v in (a, b, r)),
                      f'{100 * (ratio - 1):+.2f} {100 * (noise - 1):+.2f}')
                if key in ('cli', 'first', 'hot', 'hot_cpu'):
                    print(key, 'P95', *(f'{sorted(v)[ceil(0.95*n)-1]/unit:.5f}' for v in (a, b, r)))


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('out', type=Path)
    p.add_argument('--builds', type=Path, nargs=2, metavar=('OLD', 'NEW'))
    p.add_argument('--dual-tail', action='store_true', help='measure 102 pairs of dual-clock runs')
    args = p.parse_args()
    if args.builds:
        cpus = sorted(os.sched_getaffinity(0))
        require(len(cpus) == 2, 'select two separate physical cores with taskset')
        with TemporaryDirectory() as tmp:
            records = list(collect(Path(tmp), *args.builds, cpus, args.dual_tail))
        with args.out.open('x') as fp:
            writer = csv.DictWriter(fp, list(records[0]), lineterminator='\n')
            writer.writeheader()
            writer.writerows(records)
    else:
        with args.out.open() as fp:
            records = list(csv.DictReader(fp))
    report(records)
