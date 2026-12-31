"""Record successful reads without wiring monitor pressure into the memory map."""
import argparse
from collections import Counter
import json
from pathlib import Path
from shutil import copyfile, copytree
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from experiments.iteration.standalone import RUNTIME, isolated_run
from experiments.stage6a.oracle import vectors_text
from experiments.stage78lang import require
from experiments.stage97.protocols.apb.__main__ import hardware
from experiments.stage97.protocols.monitor import trace
from ..fabric.__main__ import exercise
from ..fabric.oracle import pins


HERE = Path(__file__).resolve().parent
INPUTS = dict(rst=1, left_data=64, left_valid=1, right_data=64, right_valid=1, dst_ready=1)
OUTPUTS = dict(left_ready=1, right_ready=1, dst_valid=1, dst_data=64, grant=2, lost=1)


def readings(bus, block):
    rows = []
    stats = Counter()
    order = [0, 1]
    slots = {}
    lost = False

    def observe():
        head = next((i for i in order if i in slots), None)
        grant = 0 if head is None else 1 << head
        return dict(left_ready=int(0 not in slots or (head == 0 and p['dst_ready'])),
                    right_ready=int(1 not in slots or (head == 1 and p['dst_ready'])),
                    dst_valid=int(head is not None), dst_data=slots.get(head, 0),
                    grant=grant, lost=int(lost))

    for cycle, (inputs, _, before) in enumerate(bus, 1):
        p = dict.fromkeys(INPUTS, 0)
        p.update(rst=inputs['rst'], dst_ready=int(not block and cycle % 7 != 6))
        if not p['rst']:
            for i, port in enumerate(('left', 'right')):
                bank = pins(before, f's{i}_')
                if bank['ack'] and not bank['wr'] and not bank['err']:
                    p[port+'_valid'] = 1
                    p[port+'_data'] = bank['addr'] * (1 << 32) + bank['rdata']
        prior = observe() if rows else None
        if p['rst']:
            stats['cancelled'] += len(slots)
            slots.clear()
            order = [0, 1]
            lost = False
        else:
            if prior['grant']:
                first = prior['grant']-1
                if p['dst_ready']:
                    stats['sent'] += 1
                    del slots[first]
                    order = [1-first, first]
                else:
                    stats['stalled'] += 1
                    order = [first, 1-first]
            stats['paired'] += p['left_valid'] & p['right_valid']
            for i, port in enumerate(('left', 'right')):
                if p[port+'_valid']:
                    stats['observed'] += 1
                    if i in slots:
                        if not lost:
                            stats.setdefault('first_loss', cycle)
                        stats['lost'] += 1
                        lost = True
                    else:
                        slots[i] = p[port+'_data']
        rows.append((p, observe(), prior))
    require(stats['observed'] == stats['sent'] + stats['cancelled'] + stats['lost'] + len(slots), stats)
    require(stats['paired'] and stats['stalled'] and bool(stats['lost']) == block, stats)
    if not block:
        require(not slots, 'undrained')
    return rows, stats


def check(work, compiler, jit, library, std, synth):
    with TemporaryDirectory() as directory:
        fabric, actual = exercise(Path(directory), compiler, jit, False, False)
    copyfile(HERE/'audit.xum', work/'audit.xum')
    copytree(library, work/'lib')
    copytree(std, work/'std')
    cmd = ['audit.xum', '--library-root', 'std', '--library-root', 'lib']
    report = {}
    for side in ('left', 'right'):
        name = f'{side}.json'
        contract = json.loads((HERE/name).read_text())
        contract['stream']['capacity'] = 2
        (work/name).write_text(json.dumps(contract))
        run = isolated_run(work, compiler)
        run('wiring', 'check', name, *cmd, error='expected capacity >= 2, accepted 1')
        copyfile(HERE/name, work/name)
        checked = json.loads(run('wiring', 'check', name, *cmd))
        sampled = checked['stream']['sampled']
        require(len(checked['checked']) == 9 and sampled['latency'] == 1
                and sampled['sent'] == sampled['delivered'] == 4
                and sampled['capacity_at_least'] == 1, checked)
        report[side] = sampled
    for block in [False, True]:
        rows, stats = readings(actual, block)
        require(stats['observed'] == fabric['interpreter']['read'], stats)
        report['blocked' if block else 'normal'] = stats
        if not block:
            short = vectors_text(SimpleNamespace(vectors=rows[:7]))
            require(short == (HERE/'short.jsonl').read_text(), 'stale tap example')
        vectors = vectors_text(SimpleNamespace(vectors=rows))
        (work/'all.jsonl').write_text(vectors)
        for engine, exe in [('interpreter', compiler), ('orc', jit)]:
            if exe is None:
                continue
            run = isolated_run(work, exe, runtime=RUNTIME if engine == 'interpreter' else ())
            data = run(*cmd, '--engine', engine, '--sim', 'all.jsonl').decode().splitlines()
            require(json.loads(data[-1]) == dict(engine=engine, samples=len(rows),
                                                  checked=len(rows), status='ok'), data[-1])
            require(trace(vectors.splitlines(), data) == rows, (block, engine))
        if synth:
            report['hardware_blocked' if block else 'hardware_normal'] = hardware(
                work, [compiler, *cmd], 'audit', INPUTS, OUTPUTS, rows)
    return report


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('compiler', type=Path)
    cli.add_argument('--jit', type=Path)
    cli.add_argument('--library-root', type=Path, default=HERE.parents[1]/'stage148arb/lib')
    cli.add_argument('--std', type=Path, default=Path('stdlib'))
    cli.add_argument('--simulation-only', action='store_true')
    args = cli.parse_args()
    with TemporaryDirectory() as directory:
        result = check(Path(directory), args.compiler.resolve(strict=True),
                       args.jit.resolve(strict=True) if args.jit else None,
                       args.library_root, args.std, not args.simulation_only)
        print(json.dumps(result, indent=2))
