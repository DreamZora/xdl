"""Host regression for asymmetric dual-clock storage on iCE40 HX8K-CT256."""
import argparse
from copy import deepcopy
import json
import os
from pathlib import Path
import re

from experiments.stage33b.__main__ import run
from experiments.stage36a.oracle import require
from experiments.stage101.devices.boot import count
from experiments.verified_system.check import cells
from . import oracle, pins


SOURCE = Path(__file__).resolve().parents[1]/'dual_capture.xum'
SHARE = Path(os.environ.get('XUMI_ICE_ROOT', '/usr'), 'share').resolve()
MODEL = SHARE/'yosys/ice40/cells_sim.v'
FORMATS = dict(v=('capture.v', 'read_verilog'), sv=('capture.sv', 'read_verilog -sv'),
               rtlil=('capture.il', 'read_rtlil'), gates=('gates.il', 'read_rtlil'))


def compile_design(work, compiler, rows):
    def save(name, events):
        (work/name).write_text(''.join(json.dumps(row) + '\n' for row in events))

    # Turn the single zero-mask simultaneous same-row operation into a real collision.
    pos, = [i for i, r in enumerate(rows) if r['inputs']['wc'] and not r['inputs']['mask']]
    fault = deepcopy(rows[:2] + rows[pos-1:pos+1])
    for r in fault[2:]:
        r['inputs']['mask'] = 1
        del r['expect']
    save('fault.jsonl', fault)
    save('events.jsonl', rows)
    command = [compiler, SOURCE]
    run(work, *command, '--events', 'fault.jsonl', log='fault.log', status=1)
    require('E_RAM_COLLISION: event 4:' in (work/'fault.log').read_text(), 'missed collision')
    trace = run(work, *command, '--events', 'events.jsonl').splitlines()
    require(json.loads(trace.pop()) == dict(engine='interpreter', status='ok', checked=len(rows),
                                            events=len(rows)) and len(trace) == len(rows), 'events')
    run(work, *command, '--emit', 'netmap', '-o', 'map.json')
    verify = []
    for fmt, (name, _) in FORMATS.items():
        run(work, *command, '--emit', fmt, '-o', name)
        verify.extend(('--verify-' + fmt, name))
    report = json.loads(run(work, *command, '--verify-map', 'map.json', *verify))
    require(report['ok'] and set(report['verified']) == {'map', *FORMATS}, report)


def map_design(work, fmt, rows):
    source, reader = FORMATS[fmt]
    if reader == 'read_rtlil':
        run(work, 'yosys', '-qp', f'{reader} {source}; check -assert; write_verilog -noattr {fmt}.v')
        raw = fmt + '.v'
    else:
        raw = source
    original = pins.simulate(work, raw, rows)
    name = fmt + '_mapped'
    run(work, 'yosys', '-qp', f'{reader} {source}; synth_ice40 -top {pins.TOP} -device hx '
        f'-json {name}.json; check -assert; write_verilog -noattr {name}.v')
    counts = count(cells(work/(name + '.json'), pins.TOP))
    require(counts['SB_RAM40_4K'] == int(fmt != 'gates'), (fmt, counts))
    mapped = pins.simulate(work, name + '.v', rows, MODEL, dict(counts, dual_capture=1))
    return dict(raw=original, mapped=mapped, cells=counts)


def placement(work, rows, counts, io):
    launcher = []
    if SHARE != Path('/usr/share'):
        launcher = ['bwrap', '--ro-bind', '/', '/', '--bind', work, work,
                    '--ro-bind', SHARE, '/usr/share']
    cmd = [*launcher, 'nextpnr-ice40', '--hx8k', '--package', 'ct256', '--pcf', 'board.pcf',
           '--threads', '1', '--seed', '41', '--placer', 'heap', '--router', 'router1', '--freq', '25']
    run(work, *cmd, '--json', 'rtlil_mapped.json', '--report', 'timing.json',
        '--write', 'routed.json', '--asc', 'pins.asc', log='route.log')
    placed = cells(work/'routed.json', 'top')
    physical = count(placed)
    require(physical['ICESTORM_RAM'] == 1 and physical['SB_IO'] == io, physical)
    site, = [c['attributes']['NEXTPNR_BEL'] for c in placed.values() if c['type'] == 'ICESTORM_RAM']
    run(work, 'yosys', '-qp', 'read_json routed.json; rename top dual_capture; '
        'write_verilog -noattr routed.v')
    routed = pins.simulate(work, 'routed.v', rows, MODEL, dict(physical, dual_capture=1, SB_RAM40_4K=1))
    tile = pins.unpack(work, site)
    chip = pins.simulate(work, 'chip.v', rows, MODEL, {'SB_RAM40_4K': 1}, tile)
    require(chip['tile_writes'] == counts['writes'] and chip['tile_reads'] == counts['reads'] + 2,
            'wrong count of committed writes or reads during reset')
    # The decoded model has been checked for exactly one WCLK(wc).
    (work/'fault.v').write_text((work/'chip.v').read_text().replace('.WCLK(wc)', '.WCLK(rc)'))
    fault = pins.simulate(work, 'fault.v', rows, MODEL, {'SB_RAM40_4K': 1}, tile, clock_fault=True)
    require(fault['event'] == 1028, ('unexpected first clock fault', fault))
    timing = json.loads((work/'timing.json').read_text())
    delays = {p['from'] + ' -> ' + p['to']: round(sum(a['delay'] for a in p['path']), 3)
              for p in timing['critical_paths']}
    route = dict(cells=physical, site=site, observations=routed, readback=chip,
                 clock_fault=fault, fmax=timing['fmax'], reported_paths_ns=delays)
    run(work, *cmd, '--json', 'gates_mapped.json', '--asc', 'gates.asc',
        log='capacity.log', status=255)
    log = (work/'capacity.log').read_text()
    needed = int(re.search(r'ICESTORM_LC:\s+(\d+)/\s+7680', log)[1])
    require(needed > 7680 and "no BELs remaining to implement cell type 'ICESTORM_LC'" in log
            and not (work/'gates.asc').exists(), 'unexplained placement refusal')
    return dict(rtlil=route, gates=dict(required_lc=needed, available_lc=7680))


def exercise(work, compiler):
    work.mkdir(parents=True)
    rows, counts = oracle.reference()
    compile_design(work, compiler, rows)
    io = pins.prepare(work, rows)
    maps = {fmt: map_design(work, fmt, rows) for fmt in FORMATS}
    result = dict(stimulus=counts, formats=maps, placement=placement(work, rows, counts, io))
    report = json.dumps(result, indent=2, sort_keys=True)
    (work/'results.json').write_text(report + '\n')
    print(report)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--compiler', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    exercise(args.out.resolve(), args.compiler.resolve(strict=True))
