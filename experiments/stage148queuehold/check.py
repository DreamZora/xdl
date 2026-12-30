"""Run native and pre-/post-synthesis checks from the same independent observations."""
from functools import cache
import json
from pathlib import Path

from experiments.stage13.hardware import logic
from experiments.stage7a.runner import check_ports, invoke, success
from experiments.stage8c.structure import require
from experiments.stage78lang.replay import bench
from experiments.stage91.widths.cost import FORMATS
from experiments.syntax.verify_rtl import check_language, run

from .oracle import contracts, ports, probes

HERE = Path(__file__).resolve().parent


def simulate(work, cmd, rows, engine, fail=None):
    text = ''.join(json.dumps(r) + '\n' for r in rows)
    (work / 'rows.jsonl').write_text(text)
    result = invoke(work, cmd, '--sim', 'rows.jsonl', '--engine', engine)
    lines = list(map(json.loads, result.stdout.splitlines()))
    if fail is None:
        success(result)
        require(lines.pop() == dict(engine=engine, samples=len(rows), checked=len(rows),
                                    status="ok"), "incomplete replay")
    else:
        i, phase, pin, expected, actual = fail
        prefix = f"E_MISMATCH: sample {i} phase={phase} signal={pin} expected={expected} actual={actual}"
        require(result.returncode == 1 and prefix in result.stderr, (prefix, result.stderr))
        rows = rows[:i-1]
    for step, (actual, row) in enumerate(zip(lines, rows, strict=True), 1):
        want = dict(sample=step, before=row.get('before'), after=row['expect'])
        require(actual == want, (step, actual, want))


def stopped(work, cmd, engine, depth, width):
    rows = probes(depth, width)
    (work / 'probe.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in rows))
    result = invoke(work, cmd, '--events', 'probe.jsonl', '--engine', engine)
    lines = list(map(json.loads, success(result).splitlines()))
    require(lines.pop() == dict(engine=engine, events=len(rows), checked=len(rows)-1,
                                status='ok'), 'incomplete probe replay')
    for actual, row in zip(lines[1:], rows[1:], strict=True):
        require(actual['after'] == row['expect'], (actual, row))
    return len(rows)


def combinational(module, depth):
    drivers = {}
    for cell in module['cells'].values():
        if cell['type'] == '$scopeinfo' or 'DFF' in cell['type']:
            continue
        pins = cell['connections']
        output, = pins['Y']
        drivers[output] = [bits[0] for name, bits in pins.items() if name != 'Y']

    @cache
    def dependencies(bit):
        if bit not in drivers:
            return {bit}
        return set().union(*(dependencies(pin) for pin in drivers[bit]))

    for key, (_, bypass, replace) in contracts(depth).items():
        for send, dest, passed in [('label', 'data', bypass), ('offer', 'valid', bypass),
                                   ('take', 'room', replace)]:
            start = module['ports'][send + '_' + key]['bits']
            end = module['ports'][dest + '_' + key]['bits']
            for src, dst in zip(start, end, strict=True):
                require((src in dependencies(dst)) == passed,
                        ('unexpected combinational dependency', key, send, dest))


def hardware(work, cmd, rows, width, depth, fail=None):
    inputs, outputs = ports(width)
    (work / 'bench.v').write_text(bench(inputs, outputs, 'desk', 2 * len(rows)))
    with (work / 'rows.txt').open('w') as f:
        for row in rows:
            for clk in [0, 1]:
                pins = dict(row['inputs'], clk=clk)
                print(''.join(f'{pins[name]:0{w}b}' for name, w in inputs.items()), file=f)
    results = {}
    for target, reader in FORMATS.items():
        dut = 'dut.' + target
        (work / dut).write_text(success(invoke(work, cmd, '--emit', target)))
        if target in ('v', 'sv'):
            check_language(work, target)
        run(work, 'yosys', '-qp',
            f'{reader} {dut}; hierarchy -check -top desk; proc; check -assert; '
            'write_verilog -noattr raw.v; synth -flatten -noabc; check -assert; scc -expect 0; '
            'write_json mapped.json; write_verilog -noattr mapped.v', timeout=90)
        module = json.loads((work / 'mapped.json').read_bytes())['modules']['desk']
        check_ports(module, inputs, outputs)
        results[target] = logic(module)
        if fail is None:
            combinational(module, depth)
        for name in [dut if target in ('sv', 'v') else 'raw.v', 'mapped.v']:
            if name != dut:
                check_language(work, 'v', Path(name).stem)
            dialect = '-g2012' if name.endswith('.sv') else '-g2001'
            run(work, 'iverilog', dialect, '-s', 'bench', '-o', 'sim', name, 'bench.v')
            lines = run(work, 'vvp', 'sim', timeout=90).splitlines()
            require(len(lines) == 2 * len(rows), name)
            first = first_error(lines, rows, outputs)
            require(first == fail, (target, name, first, fail))
    return results


def first_error(lines, rows, outputs):
    # Ignore only the first pre-reset observation.
    for i, line in enumerate(lines[1:], 1):
        phase = 'expect' if i % 2 else 'before'
        for name, text in zip(outputs, line.split(), strict=True):
            expected = rows[i // 2][phase][name]
            require(set(text) <= {'0', '1'}, (i, name, text))
            if int(text, 2) != expected:
                return i // 2 + 1, 'after' if i % 2 else 'before', name, expected, int(text, 2)
    return None
