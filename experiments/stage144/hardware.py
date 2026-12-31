"""Check F74 pin histories and count mapped cells before splitting internal nets."""
import argparse
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from experiments.stage7a.runner import check_ports
from experiments.stage8c import bench
from experiments.stage8c.hardware import FILES
from experiments.stage13.hardware import logic
from experiments.syntax.check import packed
from experiments.syntax.verify_rtl import check_language, run, yosys_read

from .baseline import vectors
from .variants import designs


def reference(n):
    width = 8 * n
    design = SimpleNamespace(top='Trial', inputs=dict(clk=1, rst=1, take=1, a=width, b=width, mask=n),
                             outputs=dict(q=width, carry=1))
    levels = []
    for row in vectors(n):
        levels.append((dict(row['inputs'], clk=0), row.get('before')))
        levels.append((dict(row['inputs'], clk=1), row['expect']))
    expected = [packed(design.outputs, pins) if pins else 'x' * (width + 1)
                for _, pins in levels]
    return design, levels, expected


def replay(work, source, expected, context):
    mode = '-g2012' if source.endswith('.sv') else '-g2001'
    run(work, 'iverilog', mode, '-s', 'tb', '-o', 'sim', source, 'bench.v', timeout=90)
    rows = run(work, 'vvp', 'sim', timeout=90).splitlines()
    if len(rows) != len(expected) + 1 or rows.pop() != 'PASS':
        raise ValueError((context, source, 'incomplete replay'))
    for index, (got, want) in enumerate(zip(rows, expected, strict=True)):
        if got != want:
            phase = 'after' if index % 2 else 'before'
            pin = 'q' if got[:-1] != want[:-1] else 'carry'
            raise ValueError((context, source, index // 2 + 1, phase, pin, want, got))


def check(work, fmt, context, design, expected):
    source = FILES[fmt]
    if fmt in ('sv', 'v'):
        check_language(work, fmt)
        load = f'{yosys_read(fmt)}; proc'
        raw = 'opt_clean; check -assert; write_json raw.json'
    else:
        load = f'read_rtlil {source}'
        raw = 'check -assert; write_json raw.json; write_verilog -noattr raw.v'
        source = 'raw.v'
    run(work, 'yosys', '-q', '-p',
        f'{load}; hierarchy -check -top Trial; design -save original; {raw}; '
        'design -load original; synth -top Trial -flatten -noabc; check -assert; '
        'scc -expect 0; select -assert-none t:$mem*; write_json mapped.json; '
        # Drop unused whole-array wire names before splitting internal nets.
        'clean -purge; splitnets; check -assert; write_json split.json; write_verilog -noattr split.v',
        timeout=120)
    costs = {}
    for stage in ('raw', 'mapped', 'split'):
        module = json.loads((work / f'{stage}.json').read_bytes())['modules'][design.top]
        check_ports(module, design.inputs, design.outputs)
        if stage != 'raw':
            costs[stage] = logic(module)
    if costs['mapped'] != costs['split'] or costs['mapped']['flops'] != sum(design.outputs.values()):
        raise ValueError((context, 'unexpected register count or split changed structure', costs))
    if source == 'raw.v':
        check_language(work, 'v', 'raw')
    check_language(work, 'v', 'split')
    replay(work, source, expected, context)
    replay(work, 'split.v', expected, context)
    return costs['mapped']


def evaluate(exe, *, baseline):
    report = []
    for n in (8, 16, 64, 65):
        design, levels, expected = reference(n)
        with TemporaryDirectory() as directory:
            work = Path(directory)
            bench.prepare(work, design, levels, clock='clk')
            cached = {}
            for variant, text in designs(n):
                if baseline and variant != 'chain':
                    continue
                arm = 'old' if baseline else variant
                (work / 'Trial.xum').write_text(text)
                outputs = {}
                for fmt, name in FILES.items():
                    subprocess.run([exe, 'Trial.xum', '-P', f'N={n}', '--emit', fmt, '-o', name],
                                   cwd=work, check=True, timeout=60)
                    artifact = (fmt, (work / name).read_bytes())
                    if artifact in cached:
                        origin, cost = cached[artifact]
                        outputs[fmt] = dict(cost, identical_to=origin)
                    else:
                        cost = check(work, fmt, (n, arm, fmt), design, expected)
                        cached[artifact] = arm, cost
                        outputs[fmt] = cost
                report.append(dict(bits=n * 8, arm=arm, observations_per_path=len(levels),
                                   outputs=outputs))
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('old', type=Path)
    parser.add_argument('new', type=Path, nargs='?')
    args = parser.parse_args()
    results = evaluate(args.old.resolve(strict=True), baseline=True)
    if args.new:
        results.extend(evaluate(args.new.resolve(strict=True), baseline=False))
    print(json.dumps(results, indent=2))
