"""Compare explicit parameter encodings across timing control and image processing."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.stage78lang.replay import require
from experiments.stage92.mask.clients import pack, testbench
from experiments.stage92.mask.replay import FORMATS, gate_cost, simulate
from experiments.stage96.runner import EMIT
from experiments.stage141events.__main__ import sandbox
from experiments.stage141hold.__main__ import compare, encode, run, trace

from .oracle import cases

HERE = Path(__file__).resolve().parent


def parameters(top, n, flag):
    if top == 'pacer':
        return dict(INTERVAL=n + 1, LEVEL=1 + flag)
    return dict(TAPS=n + 1, FILM=1 + flag)


def exercise(work, cmd, req, body, rows, engine):
    top = Path(req['top']).stem
    base = dict(req, engine=engine)
    if top == 'pacer':
        mutated = body.replace('next pulse = fire', 'next pulse = !fire')
        fault_pin, expected = 'accepted', 1
    else:
        mutated = body.replace('sample ? sum[EXTRA]', 'sample ? 0')
        fault_pin, expected = 'intensity', rows[1]['expect']['intensity']
    require(body != mutated and expected != 0, top)
    fault = dict(base, overlays={'/case/' + req['top']: mutated})
    sequence = encode([base, base, fault, base])
    first, hot, wrong, undo = run(work, [*cmd, '--session-v1'], sequence, 1)
    for reply in (first, hot, undo):
        require(reply['ok'], reply.get('diagnostic'))
        compare(reply['trace'], trace(rows, 'sim', engine))
        require(reply['artifacts'] == first['artifacts'], f'{top} stale after rollback')
    require(hot['plan_reused'] and not hot['rebuilt'], top)
    error = wrong['diagnostic']
    event = dict(index=2, kind='sample', phase='after', signal=fault_pin, expected=expected,
                 actual=0, inputs=rows[1]['inputs'])
    require(error['code'] == 'E_MISMATCH' and error['event'] == event, error)
    return first['artifacts'], event


def hardware(work, exe, req, inputs, outputs, rows, artifacts):
    top = Path(req['top']).stem
    cmd = [exe, req['top'], '--no-source-comments']
    for name, value in req['params'].items():
        cmd.extend(['-P', f'{name}={str(value).lower()}'])
    stimuli = ''.join(''.join(pack(row['inputs'], inputs)) + '\n' for row in rows)
    (work / 'rows.txt').write_text(stimuli)
    (work / 'bench.v').write_text(testbench(inputs, outputs, top, rows))
    samples = [pack(row[phase], outputs) for row in rows for phase in ('before', 'expect') if phase in row]
    costs = {}
    for fmt in FORMATS:
        costs[fmt], designs = gate_cost(work, cmd, top, fmt, inputs, outputs)
        require((work / f'dut.{fmt}').read_text() == artifacts[fmt], (top, fmt, 'CLI vs V1'))
        for design in designs:
            observed = simulate(work, design, top)
            for i, (got, expected) in enumerate(zip(observed, samples, strict=True), 1):
                require(got.split() == expected, (top, fmt, design, i, got, expected))
    return costs


def replay(exe, case, jit, synth):
    top, count, flag, inputs, outputs, rows = case
    name = top + '.xdl'
    source = (HERE / 'encoded' / name).read_text()
    params = parameters(top, count, flag)
    req = dict(version=1, top=name, params=params, sim='samples.jsonl', emit=EMIT,
               no_source_comments=True)
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work / name).write_text(source)
        (work / 'samples.jsonl').write_text(encode(rows))
        cmd = sandbox(exe, work)
        artifacts, event = exercise(work, cmd, req, source, rows, 'interpreter')
        if jit:
            require(exercise(work, cmd, req, source, rows, 'orc') == (artifacts, event), top)
        signals = artifacts['ir']['signals']
        regs = {k: s['width'] for k, s in signals.items() if s['role'] == 'register'}
        if top == 'pacer':
            require(regs == dict(pulse=1, left=max(1, count.bit_length())), regs)
        else:
            require(regs == dict(total=10), regs)
            require(sum(k.startswith('sum$gen$') for k in signals) == 1 + count, signals)
        report = dict(top=top, params=params, fault=event, registers=regs, samples=len(rows))
        if synth:
            report['costs'] = hardware(work, exe, req, inputs, outputs, rows, artifacts)
        return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('compiler', type=Path)
    parser.add_argument('--jit', action='store_true')
    parser.add_argument('--simulation-only', action='store_true')
    args = parser.parse_args()
    for case in cases():
        item = replay(args.compiler.resolve(strict=True), case, args.jit, not args.simulation_only)
        print(json.dumps(item, sort_keys=True), flush=True)
