"""Compare the explicit and generated chains inside their real consumers."""
import json

from experiments.stage33b.__main__ import run
from experiments.stage78lang import require
from experiments.stage169.frame import oracle
from experiments.stage169.response import probe, variants
from .fabric import ROOT, remote
from .fixture import Design


names = [f'{path}_{mode}' for mode in ('hand', 'generated') for path in (*oracle.MODES, 'reply', 'path')]


def build(work, compiler, key):
    path, mode = key.split('_')
    if path in ('reply', 'path'):
        args = variants.prepare(work, compiler, mode)
        if path == 'reply':
            run(work, *args, '--emit', 'sv', '-o', 'dut.sv')
            return remote()
        # The single-outstanding fabric alone cannot exercise the extra return slot.
        run(work, compiler, *variants.REPLY, '--emit', 'sv', '-o', 'dut.sv')
        clocks = ('clk_src', 'clk_dst')
        inputs = {k: w for k, w in probe.INPUTS.items() if k not in clocks}
        rows = [(row['inputs'], row.get('expect'), None) for block in (0, 20)
                for row in probe.vectors(block, True)]
        return Design('reply_path', clocks, inputs, probe.OUTPUTS, rows, reset='rst_src',
                      synchronizers=2)

    d = ROOT/'experiments/stage169/frame'
    project = 'baseline.toml' if mode == 'hand' else 'xdl.toml'
    if mode == 'generated':
        roots = [ROOT/'stdlib', ROOT/'experiments/stage167/lib', ROOT/'experiments/stage168/lib']
        flags = [arg for root in roots for arg in ('--library-root', root)]
        source = run(work, compiler, 'wiring', 'emit', d/(path+'.json'), 'chain', *flags)
        require(source == (d/'generated'/(path+'.xdl')).read_text(), ('stale chain', path))
    hardware = run(work, compiler, 'project', d/project, '--config', path, '--events', '--emit', 'sv')
    (work/'dut.sv').write_text(hardware)
    rows = []
    for i, line in enumerate((d/(path+'.jsonl')).read_text().splitlines()):
        row = json.loads(line)
        expected = {k: value for k, value in row['expect'].items() if value is not None}
        require(i == 0 or expected.keys() == oracle.OUTPUTS.keys(), (path, i))
        rows.append((row['inputs'], expected or None, None))
    clocks = ('clk', 'aux') if path == 'cross' else ('clk',)
    inputs = {k: w for k, w in oracle.inputs(path).items() if k not in clocks}
    return Design('capture', clocks, inputs, oracle.OUTPUTS, rows,
                  synchronizers=2 if path == 'cross' else 0)
