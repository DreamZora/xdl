"""Independent station-order checks, including an unclocked input change."""
import argparse
import json
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory

from experiments.holdout import submitted
from experiments.iteration.standalone import isolated_run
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


def isolated(exe, source, lib, public):
    # Only source, the chosen library and inputs are mounted in the guest.
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work / 'packing.xum').write_text(source)
        (work / 'public.jsonl').write_text(lines(public))
        copytree(lib, work / 'lib')
        run = isolated_run(work, exe, runtime=())
        req = dict(version=1, top='packing.xum', events='public.jsonl',
                   library_roots=['lib'], engine='orc')
        sequence = [req, dict(req, library_roots=[]), req]
        request = ''.join(json.dumps(item) + '\n' for item in sequence).encode()
        result = run('--session-v1', data=request, status=1)
        cold, missing, recovered = map(json.loads, result.splitlines())
        expected = [dict(event=i, after=pins) for i, (_, pins) in enumerate(public, 1)]
        expected.append(dict(checked=len(public), engine='orc', events=len(public), status='ok'))
        if (not cold['ok'] or cold['plan_reused'] or cold['trace'] != expected
                or missing['ok'] or missing['diagnostic']['code'] != 'E_IMPORT'
                or 'trace' in missing or 'artifacts' in missing
                or not recovered['ok'] or not recovered['plan_reused']
                or recovered['trace'] != expected):
            raise ValueError('cold build, missing library or recovery did not match')


def expose_receipt_latency(work, exe, key):
    text = (HERE / 'receipt_probe.xum').read_text().replace('trial.arb', key)
    (work / 'probe.xum').write_text(text)
    cmd = [exe, 'probe.xum', '--library-root', 'lib', '--events', HERE / 'probe.jsonl']
    result = invoke(work, cmd)
    expected = 'E_MISMATCH: event 3 signal=consumed expected=0 actual=4 '
    if result.returncode != 1 or expected not in result.stderr or len(result.stdout.splitlines()) != 2:
        raise ValueError(result.stderr)


def altered_components(work, cmd, design, events, args):
    # Validate the actual downstream dependence on the helpers, not just their
    # names in the instance inventory. Mutate the private test copy only.
    folder = work / 'lib' / ('std/stream' if args.std else 'trial')
    for name, old, new, fault in (
        ('arbitrate', 'shl(remaining, 1) : remaining', 'shl(remaining, 1) : zeros',
         (5, 'offered', 4, 1)),
        ('route', 'let addressed = shl(unit, index)', 'let addressed = unit',
         (3, 'offered', 4, 1)),
    ):
        path = folder / f'{name}.xum'
        text = path.read_text()
        if text.count(old) != 1:
            raise ValueError(f'{name}: misplaced mutation')
        path.write_text(text.replace(old, new))
        verify(work, cmd, design, events, fault, jit=args.jit)
        if not args.simulation_only:
            physical(work, cmd, design, events, fault)
        path.write_text(text)
        yield name, fault


def check(exe, n, work, args, arm, changed):
    folder = submitted(HERE / 'answers') / arm / '1' if changed else HERE / arm
    source = (folder / 'packing.xum').read_text()
    if changed:
        initial = (HERE / arm / 'packing.xum').read_text()
        if source.partition('{')[0] != initial.partition('{')[0]:
            raise ValueError('changed public signature')
    cmd = [exe, 'packing.xum', '-P', f'N={n}']
    if arm == 'library':
        lib = args.std or args.trial_root
        key = 'std.stream as arb' if args.std else 'trial.arb'
        copytree(lib, work / 'lib')
        source = source.replace('import trial.arb', f'import {key}')
        cmd += ['--library-root', 'lib']
    (work / 'packing.xum').write_text(source)
    ir = json.loads(success(invoke(work, cmd, '--emit', 'ir')))
    if arm == 'library':
        defs = ir['definitions']
        ns = 'std$stream' if args.std else 'trial$arb'
        names = {k: defs[v["definition"]]["module"] for k, v in defs['packing']['instances'].items()}
        if names != dict(select=ns+'$$arbitrate', distribute=ns+'$$route'):
            raise ValueError(names)
    design, events, counts = traffic(n, changed=changed)
    result = dict(n=n, arm=arm, changed=changed, events=len(events), counts=counts)
    if n == 3:
        _, public, _ = traffic(n, changed=True, public=True)
        if lines(public) != (HERE / 'public.jsonl').read_text():
            raise ValueError('public trace changed')
        if changed:
            verify(work, cmd, design, public, jit=args.jit)
            if arm == 'library' and args.static_orc:
                isolated(exe, source, lib, public)
                result['isolated'] = 'cold, E_IMPORT, replayed'
        else:
            result['counterexamples'] = {}
            if arm == 'library':
                result['mutations'] = dict(altered_components(work, cmd, design, events, args))
                expose_receipt_latency(work, exe, key)
                result['buffered_inapplicable'] = [3, 'consumed', 0, 4]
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
    roots = parser.add_mutually_exclusive_group()
    roots.add_argument('--std', type=Path)
    roots.add_argument('--trial-root', type=Path, default=HERE.parent / 'stage148arb/lib')
    parser.add_argument('--simulation-only', action='store_true')
    parser.add_argument('--jit', action='store_true')
    parser.add_argument('--static-orc', action='store_true')
    args = parser.parse_args()
    args.jit = args.jit or args.static_orc
    for changed in (False, True):
        for n in (3, 5):
            for arm in ('plain', 'library'):
                with TemporaryDirectory() as tmp:
                    print(json.dumps(check(args.compiler.resolve(), n, Path(tmp), args, arm, changed)))
