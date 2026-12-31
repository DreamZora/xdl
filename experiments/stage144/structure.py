"""Check widths, provenance, intermediate observations and a deliberately lost carry."""
import argparse
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from ..stage7d.engine_errors import complete, lines, observations
from ..stage72 import require
from .baseline import vectors
from .variants import designs


def exercise_probes(exe, work, n, chain):
    # A masked byte may differ from the current register when take is low.
    # A probe observes the planned write, not the register's post-edge value.
    lane = n - 1
    boundary = n // 2 + 1
    selected = [f'Trial.lane$gen${lane}']
    if chain:
        selected.append(f'Trial.row$gen${boundary}')
    records = list(vectors(n))
    for row in records:
        pins = row['inputs']
        total = pins['a'] + pins['b']
        for phase in ('before', 'expect'):
            if phase not in row:
                continue
            prev = row[phase]['q']
            pick = total if pins['mask'] >> lane & 1 else prev
            row[phase][selected[0]] = (pick >> (8 * lane)) & 255
            if chain:
                # Only selected bytes strictly below this index have changed.
                changed = sum(255 << (8 * i) for i in range(boundary) if pins['mask'] >> i & 1)
                row[phase][selected[1]] = (total & changed) | (prev & ~changed)
    args = [opt for name in selected for opt in ('--probe', name)]
    for engine in ('interpreter', 'orc'):
        actual = subprocess.check_output([exe, 'Trial.xum', '-P', f'N={n}', '--sim', '-',
                                          '--engine', engine, *args], input=lines(records),
                                         cwd=work, timeout=60)
        require(actual == complete(observations(records), engine, 'sim'), (n, engine, selected))
    return selected


def structure(work, exe, n, arm, text):
    (work / 'Trial.xum').write_text(text)
    cmd = [exe, 'Trial.xum', '-P', f'N={n}']
    for fmt in ('map', 'ir', 'sv', 'v'):
        subprocess.run([*cmd, '--emit', fmt, '-o', 'trial.' + fmt],
                       cwd=work, check=True, timeout=30)
    check = subprocess.check_output([*cmd, '--verify-map', 'trial.map', '--verify-v', 'trial.v',
                                     '--verify-sv', 'trial.sv'], cwd=work, timeout=30)
    require(set(json.loads(check)['verified']) == {'map', 'sv', 'v'}, check)
    ir = json.loads((work / 'trial.ir').read_bytes())
    mapping = json.loads((work / 'trial.map').read_bytes())['definitions']['Trial']['signals']
    rtl = {k: (work / ('trial.' + k)).read_text().splitlines() for k in ('sv', 'v')}
    signals = ir['signals']
    require(signals['held']['layout']['shape'] == [n], (arm, 'array layout'))
    for index in range(n):
        name = f'lane$gen${index}'
        pin = mapping[name]
        where = pin['source']
        line = text.splitlines()[where['line'] - 1]
        require(line[where['column'] - 1:where['end_column'] - 1] == 'lane', (name, where))
        require(signals[name]['width'] == 8 and signals[name]['at'] == where, (name, where))
        for fmt, src in rtl.items():
            span = pin[fmt]
            wire = src[span['line'] - 1]
            require(wire[span['column'] - 1:span['end_column'] - 1] == span['name'] == name,
                    (name, fmt, span))
            require(f"xumi:{where['line']}:{where['column']}" in wire, (name, wire))
    temporary = [s['width'] for s in signals.values() if s['role'] == 'wire']
    regs = sum(s['width'] for s in signals.values() if s['role'] == 'register')
    require(regs == 8 * n + 1, (arm, n, regs))
    rows = sum(f'wire [{8*n-1}:0] row$gen$' in line for line in rtl['sv'])
    if arm == 'old':
        require(rows == n + 1, ('wrong baseline', n, rows))
    else:
        # The initial value and final update may remain named source bindings.
        aliases = {k for k in signals if k.startswith('row$gen$')}
        require(aliases <= {'row$gen$0', f'row$gen${n}'} and rows == len(aliases),
                (arm, 'copied full-width prefix', rows, aliases))
    probes = exercise_probes(exe, work, n, arm in ('old', 'chain'))
    return dict(bits=n * 8, arm=arm, nodes=len(ir['nodes']), wire_bits=sum(temporary),
                state_bits=regs, row_buses=rows, mapped_lanes=n, probes=probes,
                sv_lines=len(rtl['sv']), sv_bytes=(work / 'trial.sv').stat().st_size)


def negative(work, exe, n, text):
    # Equivalent type, wrong hardware: suppress the carry only on a zero mask.
    wrong = text.replace('take ? bit_at(sum, W)', '(take & (mask != 0)) ? bit_at(sum, W)')
    (work / 'wrong.xum').write_text(wrong)
    (work / 'good.jsonl').write_bytes(lines(vectors(n)))
    run = subprocess.check_output([exe, 'diff', 'Trial.xum', 'wrong.xum', '-P', f'N={n}',
                                   '--sim', 'good.jsonl', '--json'], cwd=work, timeout=30)
    fault = json.loads(run)['behavior']['first_difference']
    require([fault[k] for k in ('index', 'phase', 'signal', 'old', 'new')] ==
            [3, 'after', 'carry', 1, 0], fault)


def main(old, new):
    report = []
    with TemporaryDirectory() as folder:
        work = Path(folder)
        for n in (8, 16, 64, 65):
            for arm, text in designs(n):
                cases = [('old', old)] if arm == 'chain' else []
                if new:
                    cases.append((arm, new))
                for name, exe in cases:
                    report.append(structure(work, exe, n, name, text))
                    negative(work, exe, n, text)
    return report


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('old', type=Path)
    cli.add_argument('new', type=Path, nargs='?')
    args = cli.parse_args()
    print(json.dumps(main(args.old.resolve(strict=True), args.new and args.new.resolve(strict=True)),
                     indent=2))
