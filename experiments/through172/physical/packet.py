"""Use distinct per-item and per-group schedules for the same physical application."""
from experiments.holdout import submitted
from experiments.stage33b.__main__ import run
from experiments.stage92.mask.clients import edit
from experiments.stage168.oracle import suite
from experiments.stage168.hold.oracle import workload
from .fabric import ROOT
from .fixture import Design

LIBS = {'plain': None, 'item': ROOT/'stdlib', 'group': ROOT/'stdlib'}
names = [f'{top}_{mode}' for top in ('frame', 'writeback') for mode in LIBS]
names.extend(f'{top}_{mode}' for top in ('scanner', 'cancel') for mode in ('plain', 'group'))


def build(work, compiler, key):
    top, mode = key.split('_')
    folder = ROOT/'experiments/stage168'
    args = ['-P', 'N=5']
    if top in ('scanner', 'cancel'):
        cancel = top == 'cancel'
        top = 'scanner'
        variant = 'library' if mode == 'group' else 'plain'
        folder /= 'hold'
        folder = submitted(folder/'answers')/variant/'1' if cancel else folder/variant
        inputs, outputs, rows, _ = workload(5, cancel=cancel)
    else:
        if mode != 'group':
            folder /= mode
        args.extend(('-P', 'W=8'))
        inputs, outputs, rows, _ = suite(top, 5, 8, 'item' if mode == 'item' else 'group')
    flags = ['--library-root', LIBS[mode]] if LIBS[mode] else []
    source = folder/(top+'.xum')
    if mode == 'group':
        # Keep the original independent answers intact. Rebind only the import.
        migrated = edit(source.read_text(), 'import trial.packet', 'import std.stream as packet')
        source = work/source.name
        source.write_text(migrated)
    run(work, compiler, source, *flags, *args, '--emit', 'sv',
        '-o', 'dut.sv')
    del inputs['clk']
    return Design(top, ('clk',), inputs, outputs,
                  [(r['inputs'], r['expect'], r.get('before')) for r in rows])
