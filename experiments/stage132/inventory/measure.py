"""Matched fresh and resident depth edits, ending at a checked replay."""
import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
import select
from statistics import median
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from experiments.stage78lang.replay import require
from .oracle import DEPTHS, vectors

HERE = Path(__file__).resolve().parent
ARMS = ('packed', 'inventory')
PAIRS = 101


def request(proc, packet, expected):
    proc.stdin.write(packet)
    proc.stdin.flush()
    if not select.select([proc.stdout], [], [], 15)[0]:
        raise TimeoutError('no V1 response')
    reply = json.loads(proc.stdout.readline())
    require(reply['ok'] and reply['trace'] == expected and not reply['plan_reused'], reply.keys())
    return perf_counter_ns()


def measure(root, compiler):
    packets, traces = {}, {}
    for d in DEPTHS:
        rows = list(vectors(d))[:14]
        name = f'check-{d}.jsonl'
        (root / name).write_text(''.join(json.dumps(row) + '\n' for row in rows))
        traces[d] = [dict(sample=i, before=row.get('before'), after=row['expect'])
                     for i, row in enumerate(rows, 1)]
        traces[d].append(dict(status='ok', engine='interpreter', checked=14, samples=14))
        for arm in ARMS:
            packet = dict(version=1, top=f'{arm}.xum', params=dict(D=d), emit=[], sim=name)
            packets[arm, d] = (json.dumps(packet) + '\n').encode()

    def start():
        return subprocess.Popen([compiler, '--session-v1'], cwd=root, stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    def finish(proc):
        proc.stdin.close()
        require(proc.wait(timeout=15) == 0 and not proc.stdout.read() and not proc.stderr.read(),
                'unexpected session output')

    ns = {mode: {arm: [] for arm in ARMS} for mode in ('fresh', 'resident')}
    report = dict(samples_ns=ns, load_1m=[os.getloadavg()[0]], first_ns={}, peak_kib={})
    with ExitStack() as stack:
        warm = {}
        for arm in ARMS:
            (root / f'{arm}.xum').write_bytes((HERE / f'{arm}.xum').read_bytes())
            t = perf_counter_ns()
            warm[arm] = stack.enter_context(start())
            report['first_ns'][arm] = request(warm[arm], packets[arm, 8], traces[8]) - t
        for i in range(PAIRS):
            d = DEPTHS[i % 2]
            order = ARMS if i % 4 in (0, 3) else ARMS[::-1]
            for arm in order:
                t = perf_counter_ns()
                with start() as proc:
                    ns['fresh'][arm].append(request(proc, packets[arm, d], traces[d]) - t)
                    finish(proc)
            for arm in reversed(order):
                t = perf_counter_ns()
                ns['resident'][arm].append(request(warm[arm], packets[arm, d], traces[d]) - t)
        for arm, proc in warm.items():
            lines = Path(f'/proc/{proc.pid}/status').read_text().splitlines()
            report['peak_kib'][arm] = int(next(s for s in lines if s.startswith('VmHWM:')).split()[1])
            finish(proc)
    report['load_1m'].append(os.getloadavg()[0])
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('compiler', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        data = measure(Path(tmp), args.compiler.resolve(strict=True))
    args.output.write_text(json.dumps(data, sort_keys=True) + '\n')
    for mode, arms in data['samples_ns'].items():
        for arm, times in arms.items():
            print(mode, arm, 'P50/P95 us:', median(times)/1000, sorted(times)[95]/1000)
    print('first ns', data['first_ns'], 'peak KiB', data['peak_kib'], 'load', data['load_1m'])


if __name__ == '__main__':
    main()
