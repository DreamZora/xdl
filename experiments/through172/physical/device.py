"""Place, pack, unpack and check each seed against the same independent pin oracle."""
from collections import Counter
import json
import os
from pathlib import Path
import re

from experiments.stage33b.__main__ import run
from experiments.stage36a.audit import elaborated
from experiments.stage7a.runner import check_ports
from experiments.stage78lang import require
from experiments.stage94.check import leaves
from experiments.stage94.hx8k import MHZ, SEEDS
from .coverage import endpoints
from .fixture import decl


DRIVERS = ('read_verilog -lib +/ice40/cells_sim.v; read_verilog decoded.v; '
           'hierarchy -check -top Chip; proc; check -assert; scc -expect 0')
SHARE = Path(os.environ.get('XUMI_ICE_ROOT', '/usr'), 'share').resolve()


def simulate(work, design, label, inventory):
    run(work, 'iverilog', '-g2005', '-DNO_ICE40_DEFAULT_ASSIGNMENTS', '-s', 'tb',
        '-o', label+'.vvp', label+'.v', SHARE/'yosys/ice40/cells_sim.v', 'bench.v',
        log=label+'.warnings')
    actual = elaborated(work/(label+'.vvp'))
    require(actual == inventory, (label, actual, inventory))
    trace = run(work, 'vvp', label+'.vvp')
    (work/(label+'.trace')).write_text(trace)
    return design.verify(label, trace)


def synthesize(work, shell, output):
    run(work, 'yosys', '-qp', f'read_verilog -sv dut.sv {shell}; hierarchy -check -top Chip; '
        f'synth_ice40 -top Chip -device hx -json {output}.json; scc -expect 0; '
        f'check -assert; write_verilog -noattr {output}.v', log=output+'.log')
    modules = json.loads((work/(output+'.json')).read_bytes())['modules']
    mapped = leaves(modules, 'Chip')
    mapped.pop('$scopeinfo', None)
    return modules['Chip'], mapped


def bare(work, design):
    pins = [f'input {decl(k, w)}' for k, w in design.ports.items()]
    pins.extend(f'output {decl(k, w)}' for k, w in design.outputs.items())
    (work/'plain.v').write_text('module Chip(' + ', '.join(pins) + ');\n' +
                                design.instance + '\nendmodule\n')
    core, inventory = synthesize(work, 'plain.v', 'plain')
    check_ports(core, design.ports, design.outputs)
    return inventory


def timing(report, clocks):
    setup, other = {}, {}
    for path in report['critical_paths']:
        src, dst = path['from'], path['to']
        arcs = path['path']
        delay = sum(a['delay'] for a in arcs)
        if src == dst and src.startswith('posedge '):
            name = src.split()[1]
            clock = report['fmax'][name]
            require(clock['constraint'] == MHZ and abs(delay - 1000/clock['achieved']) < .01,
                    ('clock report disagreement', src, delay))
            domain = name.split('$')[0]
            setup[domain] = dict(ns=round(delay, 3), slack_ns=round(1000/MHZ - delay, 3),
                                 launch=arcs[0]['from']['cell'], capture=arcs[-1]['to']['cell'])
        else:
            other[src+' -> '+dst] = round(delay, 3)
    require(len(setup) == len(report['fmax']), ('unmatched clocks', report['fmax']))
    return dict(setup=setup, no_registered_path=sorted(set(clocks)-setup.keys()), other_ns=other)


def place(work, design, count, seed):
    launcher = []
    if SHARE != Path('/usr/share'):
        launcher = ['bwrap', '--ro-bind', '/', '/', '--bind', work, work, '--ro-bind', SHARE, '/usr/share']
    run(work, *launcher, 'nextpnr-ice40', '--hx8k', '--package', 'ct256', '--pcf', 'board.pcf',
        '--placer', 'heap', '--router', 'router1', '--threads', '1', '--seed', str(seed),
        '--freq', str(MHZ), '--timing-allow-fail', '--json', 'mapped.json', '--write', 'placed.json',
        '--asc', 'pins.asc', '--sdf', 'timing.sdf', '--report', 'timing.json', '--detailed-timing-report',
        log='route.log')
    placed = json.loads((work/'placed.json').read_bytes())['modules']['top']
    cells = placed['cells']
    physical = Counter(c['type'] for c in cells.values())
    settings = placed['settings']
    require([settings[k] for k in ('arch.type', 'arch.package', 'placer', 'router')] ==
            ['hx8k', 'ct256', 'heap', 'router1'] and int(settings['route'], 2)
            and int(settings['place'], 2), 'unexpected placement or routing')
    require(physical['SB_IO'] == count and physical['SB_GB'] <= 8 and
            physical['ICESTORM_LC'] <= 7680, physical)
    sites = {k.removesuffix('$sb_io'): c['attributes']['NEXTPNR_BEL']
             for k, c in cells.items() if c['type'] == 'SB_IO'}
    constraints = dict(re.findall(r"constrained '([^']+)' to bel '([^']+)'",
                                  (work/'route.log').read_text()))
    require(sites == constraints, ('moved pins', sites.items() ^ constraints.items()))
    report = json.loads((work/'timing.json').read_bytes())
    times = timing(report, design.clocks)
    coverage = endpoints(placed, report, (work/'timing.sdf').read_text())
    require(len(coverage['synchronizers']) == design.synchronizers, coverage)
    run(work, 'yosys', '-qp', 'read_json placed.json; rename top Chip; write_verilog -noattr placed.v')
    routed = simulate(work, design, 'placed', physical)
    run(work, 'icepack', 'pins.asc', 'pins.bin')
    run(work, 'iceunpack', 'pins.bin', 'unpacked.asc')
    run(work, 'icepack', 'unpacked.asc', 'roundtrip.bin')
    require((work/'pins.bin').read_bytes() == (work/'roundtrip.bin').read_bytes(), 'bitstream drift')
    # IceStorm's -D segment inventory omits the carry outputs that it actually
    # emits. Check the drivers of the resulting Verilog, including carry chains.
    decoded = run(work, 'icebox_vlog', '-d', 'ct256', '-c', '-p', 'decode.pcf',
                  '-n', 'Chip', 'unpacked.asc')
    (work/'decoded.v').write_text(decoded)
    run(work, 'yosys', '-qp', DRIVERS, log='drivers.log')
    blocks = physical['ICESTORM_RAM']
    replay = simulate(work, design, 'decoded', {'SB_RAM40_4K': blocks} if blocks else {})
    require(routed == replay, ('short replay', routed, replay))
    return dict(cells=physical, **times, **coverage, bitstream_bytes=(work/'pins.bin').stat().st_size,
                placed_samples=routed, decoded_samples=replay)


def device(work, design):
    socket = design.pins(work)
    socket_net, mapped = synthesize(work, 'socket.v', 'mapped')
    if socket['loader_bits']:
        core = bare(work, design)
    else:
        check_ports(socket_net, design.ports, design.outputs)
        core = mapped
    seen = simulate(work, design, 'mapped', mapped)
    routes = {}
    for seed in SEEDS:
        result = work/str(seed)
        result.mkdir()
        for name in ('mapped.json', 'board.pcf', 'decode.pcf', 'bench.v', 'drive.txt'):
            (result/name).symlink_to('../'+name)
        routes[seed] = place(result, design, socket['pins'], seed)
        require(routes[seed]['decoded_samples'] == seen, 'incomplete phase check')
    return dict(top=design.top, rows=len(design.rows), mapped_samples=seen, socket=socket,
                bare=core, mapped=mapped, routes=routes)
