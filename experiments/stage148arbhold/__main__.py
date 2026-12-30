"""Independent station-order checks, including an unclocked input change."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.stage7a.runner import invoke, success
from experiments.stage8c import bench, hardware
from experiments.stage8c.simulation import trace
from experiments.stage13.hardware import logic
from .oracle import traffic

HERE = Path(__file__).resolve().parent


def lines(events):
    return ''.join(json.dumps(dict(inputs=p, expect=e), separators=(',', ':')) + '\n'
                   for p, e in events)


def faults(events):
    # Change pins on a single event; the original expected outputs stay fixed.
    for name, at, change, fault in [
        ('reroute', 3, dict(offers=1), ('offered', 4, 1)),
        ('reselect', 5, dict(offers=1), ('offered', 4, 1)),
        ('missing', 6, dict(receipts=6), ('complete', 1, 0)),
    ]:
        pins, expected = events[at - 1]
        altered = list(events)
        altered[at - 1] = (pins | change, expected)
        yield name, altered, (at, *fault)


def verify(work, cmd, design, events, fault=None, jit=False):
    opts = ['--events', 'events.jsonl']
    (work / 'events.jsonl').write_text(lines(events))
    trace(invoke(work, cmd, *opts), design, events, False, fault)
    if not fault:
        trace(invoke(work, cmd, *opts, '--known-bits'), design, events, True, None)
    if jit:
        result = invoke(work, cmd, *opts, '--engine', 'orc')
        if fault:
            trace(result, design, events, False, fault)
        else:
            rows = list(map(json.loads, success(result).splitlines()))
            expected = [dict(event=i, after=values) for i, (_, values) in enumerate(events, 1)]
            expected.append(dict(checked=len(events), engine='orc', events=len(events), status='ok'))
            if rows != expected:
                raise ValueError('ORC trace mismatch')


def physical(work, cmd, design, events, fault=None):
    bench.prepare(work, design, events)
    costs = {}
    for fmt, path in hardware.FILES.items():
        success(invoke(work, cmd, '--emit', fmt, '-o', path))
        hardware.replay(work, design, events, fmt, fault)
        costs[fmt] = logic(json.loads((work / 'mapped.json').read_text())['modules']['packing'])
    return costs


def check(exe, n, work, args):
    source = (HERE / 'plain/packing.xdl').read_text()
    (work / 'packing.xdl').write_text(source)
    cmd = [exe, 'packing.xdl', '-P', f'N={n}']
    design, events, counts = traffic(n)
    result = dict(events=len(events), counts=counts)
    if n == 3:
        _, public, _ = traffic(n, changed=True, public=True)
        if lines(public) != (HERE / 'public.jsonl').read_text():
            raise ValueError('public trace changed')
        result['counterexamples'] = {}
        for name, altered, fault in faults(events):
            verify(work, cmd, design, altered, fault, jit=args.jit)
            if not args.simulation_only:
                physical(work, cmd, design, altered, fault)
            result['counterexamples'][name] = fault
    verify(work, cmd, design, events, jit=args.jit)
    if not args.simulation_only:
        result['cost'] = physical(work, cmd, design, events)
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('compiler', type=Path)
    parser.add_argument('--simulation-only', action='store_true')
    parser.add_argument('--jit', action='store_true')
    args = parser.parse_args()
    for n in (3, 5):
        with TemporaryDirectory() as tmp:
            print(json.dumps(check(args.compiler.resolve(), n, Path(tmp), args)))
