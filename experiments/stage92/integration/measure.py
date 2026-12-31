"""Measure V1 replay with two old roots, an expanded root and an isolated extra key."""
import argparse
from contextlib import ExitStack, contextmanager
from itertools import permutations
import json
from pathlib import Path
from platform import platform
import select
from shutil import copytree
from statistics import median
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from xumi_tools.project import digest
from . import HERE, ROOT, expected
from .check import checkout, equal, fixture, LIBRARY

COUNT = 101
LABELS = ('base', 'control', 'expanded', 'standalone')
PHASES = ('fresh', 'repeat', 'error', 'repair')
ORDERS = tuple(LABELS[i:] + LABELS[:i] for i in range(len(LABELS)))


@contextmanager
def session(work, exe, *, faults):
    with subprocess.Popen([exe, '--session-v1'], cwd=work, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
        try:
            yield process
        finally:
            process.stdin.close()
            equal(process.wait(timeout=30), int(faults), 'session status')
            equal((process.stdout.read(), process.stderr.read()), (b'', b''), 'extra output')


def encode(overlays):
    obj = dict(version=1, top='LimitStage.xdl', library_roots=['stdlib'], emit=[],
               sim='short.jsonl', overlays=overlays)
    return (json.dumps(obj) + '\n').encode()


def request(proc, packet, phase, trace, start):
    proc.stdin.write(packet)
    proc.stdin.flush()
    if not select.select([proc.stdout], [], [], 10)[0]:
        raise TimeoutError('V1 request stalled')
    reply = json.loads(proc.stdout.readline())
    equal(reply.get('notices'), None, 'unexpected notices')
    if phase == 'error':
        err = reply['diagnostic']
        equal((err['code'], err['primary'], err['instance']), ('E_NAME', dict(
            file='LimitStage.xdl', line=18, column=15, end_column=22), 'LimitStage'), phase)
    else:
        equal(reply['trace'], trace, 'legacy samples')
        equal(reply['artifacts'], {}, 'misplaced output')
        equal(reply['plan_reused'], phase == 'repeat', 'replay cache')
        equal(len(reply['rebuilt']), {'fresh': 4, 'repeat': 0, 'repair': 1}[phase], 'rebuild count')
    return perf_counter_ns() - start


def run(tmp, exe, pilot=False):
    base, expanded = checkout(tmp, LIBRARY)
    labels = LABELS[:-1] if pilot else LABELS
    orders = tuple(permutations(labels)) if pilot else ORDERS
    apps = {label: tmp / (label if pilot else f"app-{i}") for i, label in enumerate(labels)}
    for key, path in apps.items():
        fixture(path)
        copytree(base if key in ('base', 'control') else expanded, path / 'stdlib')
        if key == 'standalone':
            # All extra source files remain present. Only the index reachable
            # from this old program reverts to its original set of members.
            std = path / 'stdlib/std'
            (std / 'numeric.xdl').write_bytes((base / 'std/numeric.xdl').read_bytes())
            (std / 'rounding.xdl').write_text(
                'library Rounding { export XRoundEven from "XRoundEven.xdl" }\n')
    trace = expected([json.loads(s) for s in (apps['base'] / 'short.jsonl').read_text().splitlines()],
                     'interpreter')
    text = (apps['base'] / 'LimitStage.xdl').read_text()
    broken = text.replace('drive clipped', 'drive clopped')
    targets = {label: str(path / 'LimitStage.xdl') for label, path in apps.items()}
    samples = {k: {p: [] for p in PHASES} for k in labels}
    peak = {}
    packet = encode({})
    with ExitStack() as stack:
        warm = {k: stack.enter_context(session(apps[k], exe, faults=True)) for k in labels}
        repeats = {k: packet for k in labels}
        for k in labels:
            request(warm[k], packet, 'fresh', trace, perf_counter_ns())
        for i in range(COUNT):
            for k in orders[i % len(orders)]:
                start = perf_counter_ns()
                with session(apps[k], exe, faults=False) as fresh:
                    samples[k]['fresh'].append(request(fresh, packet, 'fresh', trace, start))
            for j, phase in enumerate(PHASES[1:], 1):
                for k in orders[(i+j) % len(orders)]:
                    overlay = broken if phase == 'error' else f'{text}// edit {i:03d}\n'
                    data = repeats[k] if phase == 'repeat' else encode({targets[k]: overlay})
                    elapsed = request(warm[k], data, phase, trace, perf_counter_ns())
                    samples[k][phase].append(elapsed)
                    if phase == 'repair':
                        repeats[k] = data
        for k, proc in warm.items():
            lines = Path(f'/proc/{proc.pid}/status').read_text().splitlines()
            peak[k] = int(next(s for s in lines if s.startswith('VmHWM:')).split()[1])
    return dict(platform=platform(), compiler=digest(exe), samples_ns=samples, peak_kib=peak)


def summary(report):
    result = {}
    labels = LABELS if 'standalone' in report['samples_ns'] else LABELS[:-1]
    equal(set(report['samples_ns']), set(labels), 'versions')
    for phase in PHASES:
        result[phase] = {}
        for k in labels:
            values = report['samples_ns'][k][phase]
            equal(len(values), COUNT, 'sample count')
            if any(type(v) is not int or v <= 0 for v in values):
                raise ValueError('invalid timing')
            result[phase][k] = [round(x / 1000, 2) for x in (
                median(values), sorted(values)[(95 * COUNT - 1) // 100])]
    return result


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--compiler', type=Path, default=ROOT / 'target/stage92/default/release/xdl')
    cli.add_argument('--read', type=Path, default=HERE / 'latency.json')
    cli.add_argument('--out', type=Path, help='perform new measurement in Linux and save JSON')
    cli.add_argument('--pilot', action='store_true', help='reproduce three-root pilot with --out')
    args = cli.parse_args()
    if args.out:
        with TemporaryDirectory() as path:
            report = run(Path(path), args.compiler.resolve(strict=True), args.pilot)
        args.out.write_text(json.dumps(report, sort_keys=True) + '\n')
    else:
        report = json.loads(args.read.read_text())
    print('Peak KiB', report['peak_kib'])
    print('P50, P95 us', json.dumps(summary(report), indent=2))


if __name__ == '__main__':
    main()
