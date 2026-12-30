"""Synthesize both clock domains and the external digest consumer in one project."""
from shutil import copyfile

from experiments.stage33b.__main__ import run
from experiments.stage172.system.receiver.check import export
from .fabric import ROOT
from .fixture import Design


colors = ('red', 'blue')
names = [f'{cfg}_{mode}' for cfg in colors for mode in ('original', 'extended', 'fixed', 'param')]
HERE = ROOT/'experiments/stage172/system'


def build(work, compiler, key):
    from experiments.stage172.system.oracle import INPUTS, STATION, suite

    cfg, mode = key.split('_')
    original = mode == 'original'
    roots = ['--library-root', ROOT/'experiments/stage167/lib',
             '--library-root', ROOT/'experiments/stage168/lib']
    path = HERE/'hand/replies.xdl'
    if mode in ('fixed', 'param'):
        path = work/'replies.xdl'
        path.write_text(run(work, compiler, 'wiring', 'emit', HERE/'replies.json', 'chain', *roots))
    source = HERE/'original' if original else HERE
    args = [*roots, '--lib', path, '--lib', source/'burst.xdl']
    run(work, compiler, 'expand', HERE/'sampler.xdl.in', '--config', HERE/(cfg+'.toml'),
        '--root', ROOT, '-o', 'sampler.xdl', *args)
    sampler = run(work, compiler, 'sampler.xdl', *args, '--emit', 'sv')
    for f in ('tb.sv', 'digest.xdl'):
        copyfile(HERE/'receiver'/f, work/f)
    flags = ['BLUE'] if cfg == 'blue' else []
    if mode == 'param':
        digest = export(work, [compiler], 'parametric', '--parametric')
        flags.append('PARAMETRIC')
    else:
        digest = export(work, [compiler], cfg, '-P', 'PARITY='+str(cfg == 'blue').lower())
    defines = ''.join(f'`define {flag}\n' for flag in flags)
    receiver = (HERE/'receiver/receiver.sv').read_text()
    station = (HERE/'station.sv').read_text()
    (work/'dut.sv').write_text('\n'.join([defines, sampler, digest, receiver, station]))
    clocks = ('clk', 'sense_clk')
    inputs = {k: w for k, w in INPUTS.items() if k not in clocks}
    rows = [(values, expected, None) for _, values, expected in
            suite(cfg, original=original, station=True)]
    return Design('station', clocks, inputs, STATION, rows, synchronizers=4)
