"""Compare the handwritten and generated front ends on the same beat-level assignments."""
from pathlib import Path

from experiments.stage33b.__main__ import run
from experiments.stage151.fabric.__main__ import HERE, INGRESS, PANEL
from experiments.stage166.oracle import ports, suite
from .fixture import Design

ROOT = Path(__file__).resolve().parents[3]
names = ('hand', 'two', 'three', 'remote')


def remote():
    from experiments.stage167.oracle import INPUTS, OUTPUTS, suite as timeline
    clocks = ('clk', 's2_clk')
    inputs = {k: w for k, w in INPUTS.items() if k not in clocks}
    rows = [(p, expected, None) for period in ((2, 5), (5, 2))
            for _, p, expected in timeline(*period)]
    return Design('fabric', clocks, inputs, OUTPUTS, rows, synchronizers=4)


def build(work, compiler, key):
    run(work, compiler, 'regmap', PANEL, '--out', 'banks')
    flags = ['--lib', 'banks/panel.xum', '--library-root', HERE/'lib', '--library-root', INGRESS]
    if key == 'hand':
        source = HERE/'two_windows.xum'
        top = 'two_windows'
    else:
        source = 'fabric.xum'
        top = 'fabric'
        d = ROOT/'experiments/stage166'
        config = d/(key+'.toml')
        if key == 'remote':
            bridge = ROOT/'experiments/stage167'
            flags.extend(('--lib', bridge/'remote.xum', '--library-root', bridge/'lib'))
            config = bridge/'cross.toml'
        run(work, compiler, 'expand', d/'fabric.xum.in', '--root', ROOT, '--config', config,
            '-o', source, *flags)
    run(work, compiler, source, *flags, '--emit', 'sv', '-o', 'dut.sv')
    if key == 'remote':
        return remote()
    n = 3 if key == 'three' else 2
    return Design(top, ('clk',), *ports(n, True), suite(n))
