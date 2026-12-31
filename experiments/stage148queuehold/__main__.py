"""Replay the sealed packing desk and its unmodified priority edits."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.holdout import submitted
from experiments.stage7a.runner import invoke, success
from experiments.stage8c.structure import require
from .check import HERE, hardware, simulate, stopped
from .cones import cones
from .oracle import trajectory


def instances(work, cmd, namespace, depth, width):
    ir = json.loads(success(invoke(work, cmd, '--emit', 'ir')))
    defs = ir['definitions']
    calls = defs['desk']['instances']
    expected = {name: ('cut', dict(MODE=i))
                for i, name in enumerate(('send_slot', 'halt', 'back'), 1)}
    expected.update({name: ('ram_fifo', dict(D=depth, EMPTY=i, FULL=1))
                     for i, name in enumerate(('regular', 'express'), 1)})
    require(calls.keys() == expected.keys(), calls.keys())
    for name, (module, params) in expected.items():
        unit = defs[calls[name]['definition']]
        require(unit['module'] == f'{namespace}$${module}' and unit['parameters'] == params,
                (name, unit['module'], unit['parameters']))
        for signal in ['src_data', 'dst_data']:
            layout = unit['signals'][signal]['layout']
            require(layout['name'] == 'Ticket' and layout['width'] == width, layout)
    banks = json.loads(success(invoke(work, [cmd[0], 'memory', *cmd[1:]])))['banks']
    require({m['path'] for m in banks} == {'desk.regular.cells', 'desk.express.cells'}, banks)
    for bank in banks:
        fields = [(f['low'], f['width']) for f in bank['word']['layout']['fields']]
        require(fields == ([(11, 2)] if width == 13 else []) + [(8, 3), (0, 8)], fields)
        require(bank['depth'] == depth and bank['width'] == width and bank['word']['type'] == 'Ticket',
                bank)
        require(bank['read']['mode'] == 'read_new' and bank['read']['latency'] == 1, bank)
        for mode in ['read', 'write']:
            control = bank[mode]['control']
            require(control['clock'] == 'clk' and control['edge'] == 'Rising', control)


def defects(work, cmd, rows, engines, synth):
    source = work / 'desk.xum'
    good = source.read_text()
    other = good.replace('    sync rising', '    struct Other { dest: uint[3], serial: uint[8] }\n    sync rising')
    source.write_text(other.replace('unpack(Ticket, label_r)', 'unpack(Other, label_r)'))
    reject = invoke(work, cmd, '--emit', 'sv')
    require(reject.returncode == 1 and not reject.stdout and 'E_TYPE' in reject.stderr
            and 'Ticket' in reject.stderr and 'Other' in reject.stderr, reject.stderr)
    faults = [
        ('label_r)', 'label_r ^ 256)', (2, 'after', 'data_r', 1080, 1336)),
        ('room_b = back.src.ready', 'room_b = back.src.ready | take_b',
         (16, 'before', 'room_b', 0, 1)),
    ]
    for old, new, first in faults:
        require(good.count(old) == 1, old)
        source.write_text(good.replace(old, new))
        for engine in engines:
            simulate(work, cmd, rows, engine, first)
        if synth:
            hardware(work, cmd, rows, 11, 3, first)
        source.write_text(good)
    return [first for _, _, first in faults]


def check(work, compiler, lib, namespace, arm, depth, upgrade, synth, engines):
    folder = submitted(HERE / 'submissions') / arm / '1' if upgrade else HERE / arm
    source = (folder / 'desk.xum').read_text()
    cmd = [compiler, 'desk.xum', '-P', f'D={depth}']
    if arm == 'typed':
        if namespace == 'std$stream':
            source = source.replace('import trial.queue', 'import std.stream as queue')
        cmd += ['--library-root', lib]
    (work / 'desk.xum').write_text(source)
    width = 13 if upgrade else 11
    rows, counts = trajectory(depth, upgrade=upgrade)
    result = dict(arm=arm, width=width, depth=depth, steps=len(rows), counts=counts)
    if arm == 'typed':
        instances(work, cmd, namespace, depth, width)
        if not upgrade and depth == 3:
            result['faults'] = defects(work, cmd, rows, engines, synth)
    if depth == 3:
        if upgrade:
            public, _ = trajectory(depth, upgrade=True, public=True)
            simulate(work, cmd, public, 'interpreter')
        else:
            short = list(map(json.loads, (HERE / 'short.jsonl').read_text().splitlines()))
            require(short == rows[:16], 'stale desk trace')
    for engine in engines:
        simulate(work, cmd, rows, engine)
        result['probes'] = stopped(work, cmd, engine, depth, width)
    if synth:
        result['cost'] = hardware(work, cmd, rows, width, depth)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('compiler', type=Path)
    roots = parser.add_mutually_exclusive_group()
    roots.add_argument('--trial', type=Path, default=HERE.parent / 'stage148queue/lib')
    roots.add_argument('--std', type=Path)
    action = parser.add_mutually_exclusive_group()
    action.add_argument('--simulation-only', action='store_true')
    action.add_argument('--cones', action='store_true', help='compare single-lane cones only')
    parser.add_argument('--orc', action='store_true')
    args = parser.parse_args()
    engines = ['interpreter', 'orc'] if args.orc else ['interpreter']
    exe = args.compiler.resolve(strict=True)
    library = (args.std or args.trial).resolve(strict=True)
    for upgrade in (False, True):
        if args.cones:
            for arm in ['typed', 'plain']:
                costs = cones(exe, library, bool(args.std), arm, upgrade)
                print(json.dumps(dict(arm=arm, width=13 if upgrade else 11, lanes=costs)))
            continue
        for depth in ([3, 5, 8, 7] if upgrade else [3, 5, 8]):
            for arm in ['typed', 'plain']:
                with TemporaryDirectory() as tmp:
                    result = check(Path(tmp), exe, library, 'std$stream' if args.std else 'trial$queue',
                                   arm, depth, upgrade, not args.simulation_only, engines)
                    print(json.dumps(result, sort_keys=True), flush=True)


if __name__ == '__main__':
    main()
