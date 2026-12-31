"""Independent files, repeated baselines, rotated orders and exact checked replies."""
import argparse
import csv
import json
import os
from pathlib import Path
from shutil import copy
from statistics import median
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from ..stage7d.engine_errors import complete, lines, observations
from ..stage72 import require
from ..stage74 import encoded
from ..stage87counter.__main__ import child, exchange
from ..stage111.__main__ import peak
from ..stage141ram.measure import cpu_ns
from ..stage143perf.__main__ import probe
from .baseline import vectors
from .variants import designs

TOP = 'Trial.xum'
SIZES = (8, 64)
ROUNDS = 12


def prepare(root, n, seq):
    # Keep both executable names and stimulus formats identical in every arm.
    files = [f'sim-{n}.jsonl', 'one.jsonl', 'edit.jsonl']
    for path, data in zip(files, [seq, seq[:1], [next(vectors(n + 1))]], strict=True):
        (root / path).write_bytes(lines(data))
    (root / f'{n}.json').write_bytes(encoded(dict(sources=[TOP], params=dict(N=n))))
    export = [TOP, '-P', f'N={n}', '--emit', 'sv']
    reference = subprocess.check_output([root / "xumi", *export], cwd=root, timeout=30)
    require(b'module Trial(' in reference, (n, 'missing SV'))
    jobs = {'export': (export, reference)}
    text = (root / TOP).read_text()
    for engine in ('interpreter', 'orc'):
        trace = complete(observations(seq), engine, 'sim')
        cmd = [TOP, '-P', f'N={n}', '--engine', engine, '--sim', files[0], '--batch-size', '256']
        jobs[engine, 'cli'] = cmd, trace
        req = dict(version=1, top=TOP, params=dict(N=n), engine=engine, sim=files[0])
        for phase, hit in [('first', False), ('hot', True)]:
            header = dict(version=1, top='Trial', ok=True, artifacts={}, timing_rebound=not hit,
                          plan_reused=hit, reused=['Trial'] if hit else [],
                          rebuilt=[] if hit else ['Trial'])
            expected = encoded(header)[:-2] + b',"trace":[' + trace[:-1].replace(b'\n', b',') + b']}\n'
            jobs[engine, phase] = encoded(req), expected
        bad = text.replace('a +& b', 'a +% b')
        jobs[engine, 'fault'] = encoded(req | dict(overlays={str(root / TOP): bad}))
        jobs[engine, 'repair'] = encoded(req | dict(sim=files[1]))
        jobs[engine, 'edit'] = encoded(req | dict(sim=files[2], params=dict(N=n + 1)))
    return jobs


def checked_sample(root, n, arm, engine, jobs):
    cmd, trace = jobs[engine, 'cli']
    exe = root / 'xumi'
    cpu = cpu_ns()
    begin = perf_counter_ns()
    run = subprocess.run([exe, *cmd], cwd=root, timeout=60, capture_output=True, check=True)
    result = dict(cli=perf_counter_ns()-begin, cli_cpu=cpu_ns()-cpu)
    require(run.stdout == trace and not run.stderr, (n, arm, engine, 'cli'))
    with child(root, exe, 1) as proc:
        for phase in ('first', 'hot'):
            frame, want = jobs[engine, phase]
            data, stats = exchange(proc, frame, False)
            result.update({phase: stats['wall'], phase+'_cpu': stats['cpu'], phase+'_wait': stats['wait']})
            require(data == want, (n, arm, engine, phase, data[:200]))
        result['peak_kib'] = peak(proc)
        data, stats = exchange(proc, jobs[engine, 'fault'], False)
        result['fault'] = stats['wall']
        failed = json.loads(data)
        d = failed['diagnostic']
        require(not failed['ok'] and 'artifacts' not in failed and d['code'] == 'E_TYPE'
                and f'expected Uint({8*n+1}), got Uint({8*n})' in d['message']
                and d['primary']['line'] == 10 and d['primary']['column'] == 34, failed)
        for phase in (('repair', 'edit') if arm != 'listed' else ('repair',)):
            data, stats = exchange(proc, jobs[engine, phase], False)
            result[phase] = stats['wall']
            reply = json.loads(data)
            edited = phase == 'edit'
            require(reply['ok'] and reply['plan_reused'] == (not edited)
                    and bool(reply['rebuilt']) == edited and
                    reply['trace'] == [*observations([next(vectors(n + edited))]),
                                        dict(engine=engine, status='ok', samples=1, checked=1)], reply)
    export, reference = jobs['export']
    begin = perf_counter_ns()
    sv = subprocess.check_output([exe, *export], cwd=root, timeout=30)
    result['sv'] = perf_counter_ns() - begin
    require(sv == reference, (arm, engine, 'unstable SV'))
    fields = probe(root, root / 'engine_reuse', n, engine, jobs, 'new')
    return result | fields


def cases(directory, old, test):
    series = {}
    for n in SIZES:
        seq = list(vectors(n))
        sources = dict(designs(n))
        versions = {'old': old, 'repeat': old}
        if test:
            versions.update(dict.fromkeys(sources, test))
        series[n] = {}
        for arm, (binary, runner) in versions.items():
            root = directory / str(n) / arm
            root.mkdir(parents=True)
            copy(binary, root / 'xumi')
            copy(runner, root / 'engine_reuse')
            (root / TOP).write_text(sources['chain' if arm in ('old', 'repeat') else arm])
            series[n][arm] = root, prepare(root, n, seq)
    return series


def collect(series, cpus):
    for window, cpu in enumerate(cpus):
        os.sched_setaffinity(0, {cpu})
        for i in range(ROUNDS):
            for n in (SIZES if not window else reversed(SIZES)):
                group = series[n]
                order = list(group)
                offset = i % len(order)
                order = order[offset:] + order[:offset]
                if (window + i // len(order)) % 2:
                    order.reverse()
                for engine in (('interpreter', 'orc') if (window+i) % 2 else ('orc', 'interpreter')):
                    for pos, arm in enumerate(order):
                        root, jobs = group[arm]
                        times = checked_sample(root, n, arm, engine, jobs)
                        yield dict(cpu=cpu, trial=i+1, bits=n*8, engine=engine, arm=arm, pos=pos,
                                   load=round(os.getloadavg()[0], 2), **times)


def summary(data):
    for cpu in sorted({r['cpu'] for r in data}):
        for n in SIZES:
            for engine in ('interpreter', 'orc'):
                group = [r for r in data if (r['cpu'], r['bits'], r['engine']) == (cpu, n*8, engine)]
                arms = {key: [r for r in group if r['arm'] == key] for key in dict.fromkeys(
                    r['arm'] for r in group)}
                for arm, rows in arms.items():
                    require([row['trial'] for row in rows] == list(range(1, ROUNDS+1)), 'missing pairs')
                    metrics = []
                    for key in ('cli', 'first', 'hot', 'kernel'):
                        ms = median(row[key] for row in rows) / 1e6
                        pairs = zip(arms['old'], arms['repeat'], rows, strict=True)
                        delta = median((b[key] / a[key] if arm == 'repeat'
                                        else c[key] / (a[key] * b[key])**0.5) - 1
                                       for a, b, c in pairs)
                        metrics.append(f'{key}={ms:.4f}' + (f'/{100*delta:+.2f}%' if arm != 'old' else ''))
                    print(cpu, 8*n, engine, arm, *metrics)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('old', type=Path)
    cli.add_argument('prior_probe', type=Path)
    cli.add_argument('--run', type=Path, nargs=3, metavar=('CANDIDATE', 'PROBE', 'CSV'))
    args = cli.parse_args()
    with TemporaryDirectory() as directory:
        test = tuple(args.run[:2]) if args.run else None
        series = cases(Path(directory), (args.old, args.prior_probe), test)
        if not test:
            for n in SIZES:
                work, jobs = series[n]['old']
                for engine in ('interpreter', 'orc'):
                    checked_sample(work, n, 'old', engine, jobs)
            print('baseline: full traces, carry diagnostic, repair and parameter edit passed')
            return
        cpus = sorted(os.sched_getaffinity(0))
        require(len(cpus) == 2, 'pin to two separate cores')
        data = list(collect(series, cpus))
    with args.run[2].open('x') as fp:
        writer = csv.DictWriter(fp, data[0].keys(), lineterminator='\n')
        writer.writeheader()
        writer.writerows(data)
    summary(data)


if __name__ == '__main__':
    main()
