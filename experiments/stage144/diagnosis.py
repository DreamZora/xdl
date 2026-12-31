"""Diagnose the first width error after a full replay."""
import argparse
import csv
import json
import os
from pathlib import Path
from shutil import copy
from statistics import median
import subprocess
from tempfile import TemporaryDirectory

from ..stage7d.edits import finish
from ..stage72 import require
from ..stage74 import encoded
from ..stage87counter.__main__ import exchange
from .baseline import HERE, vectors
from .measure import TOP, ROUNDS, prepare


def minor(pid):
    return int(Path(f'/proc/{pid}/stat').read_text().split()[9])


def check(work, exe, jobs, mode):
    # Process-local allocator control, diagnostic only.
    env = os.environ.copy()
    if mode == 'heap':
        env['MALLOC_MMAP_THRESHOLD_'] = '2097152'
    req = jobs['interpreter', 'fault']
    if mode == 'build':
        msg = json.loads(req)
        del msg['sim'], msg['engine']
        req = encoded(msg)
    with subprocess.Popen([exe, '--session-v1'], cwd=work, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env) as p:
        for phase in ('first', 'hot'):
            frame, expected = jobs['interpreter', phase]
            require(exchange(p, frame, False)[0] == expected, phase)
        result = {}
        for name in ('fault', 'again'):
            pages = minor(p.pid)
            data, timing = exchange(p, req, False)
            result[name+'_minor'] = minor(p.pid)-pages
            d = json.loads(data)['diagnostic']
            require(d['code'] == 'E_TYPE' and d['primary']['column'] == 34, d)
            result[name] = timing['wall']
            result[name+'_cpu'] = timing['cpu']
        finish(p, 1)
        return result


def collect(old, new, cpus, work):
    tools = dict(old=copy(old, work/'old'), repeat=copy(old, work/'repeat'), chain=copy(new, work/'xumi'))
    (work/TOP).write_text((HERE/TOP).read_text())
    jobs = prepare(work, 64, list(vectors(64)))
    modes = ('request', 'build', 'heap')
    for cpu in cpus:
        os.sched_setaffinity(0, {cpu})
        for i in range(ROUNDS):
            for mode in modes if i % 2 else reversed(modes):
                group = tuple(tools)
                order = group[i % 3:] + group[:i % 3]
                for label in (order if i % 2 else reversed(order)):
                    yield dict(cpu=cpu, mode=mode, trial=i+1, arm=label,
                               **check(work, tools[label], jobs, mode))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for arg in ('old', 'new', 'out'):
        cli.add_argument(arg, type=Path)
    args = cli.parse_args()
    cpus = sorted(os.sched_getaffinity(0))
    require(len(cpus) == 2, 'pin to two cores')
    with TemporaryDirectory() as tmp:
        data = list(collect(args.old, args.new, cpus, Path(tmp)))
    with args.out.open('x') as stream:
        out = csv.DictWriter(stream, list(data[0]), lineterminator='\n')
        out.writeheader()
        out.writerows(data)
    for cpu in cpus:
        for mode in ('request', 'build', 'heap'):
            group = [r for r in data if (r['cpu'], r['mode']) == (cpu, mode)]
            arms = [[r for r in group if r['arm'] == k] for k in ('old', 'repeat', 'chain')]
            for key in ('fault', 'fault_cpu', 'fault_minor', 'again', 'again_cpu', 'again_minor'):
                scale = 1 if key.endswith('minor') else 1000
                print(cpu, mode, key, *(round(median(r[key] for r in arm) / scale, 2) for arm in arms))


if __name__ == '__main__':
    main()
