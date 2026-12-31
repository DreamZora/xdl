"""Rebuild R8, route the ECP5 design and verify each simulation boundary."""

import argparse
from collections import Counter
from itertools import groupby
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import re
import subprocess

from ..r8.board import route
from ..r8.board.review import PORTS, counts
from .physical import require, write_view
from .pins import inspect

HERE = Path(__file__).resolve().parent
SYNTH = 'read_verilog -sv design.sv board.sv; synth_ecp5 -top board -json mapped.json; check -assert'
PNR = ['--lpf', 'board.lpf', '--json', 'mapped.json', '--report', 'report.json',
       '--write', 'physical.json', '--textcfg', 'device.cfg']
PRIMITIVES = {'LUT4', 'PFUMX', 'L6MUX21', 'CCU2C', 'TRELLIS_FF', 'TRELLIS_IO', 'TRELLIS_DPR16X4'}


def run(work, command, reject=False):
    job = subprocess.run(command, cwd=work, timeout=1200, text=True, capture_output=True)
    if reject:
        require(job.returncode != 0, 'expected unsupported raw netlist')
        return job.stderr
    if job.returncode or job.stderr:
        raise ValueError(job.stderr[:1000])
    return job.stdout


def simulate(work, model, view):
    if view == 'rtl':
        files = ['board.sv', 'design.sv']
    else:
        files = [view+'.v']
    if view in ('mapped', 'raw'):
        source = 'mapped.json; hierarchy -top board' if view == 'mapped' else 'physical.json; rename top board'
        run(work, ['yosys', '-qp', f'read_json {source}; write_verilog -noattr {view}.v'])
    library = model
    if view == 'packed':
        # In this locked release the nested generate block declares a *local*
        # FCO instead of driving the output. Do not modify the installed library.
        source = model.read_text()
        require(source.count("wire FCO =") == 1, 'unexpected carry model')
        library = work/'packed_cells.v'
        library.write_text(source.replace("wire FCO =", "assign FCO ="))
    command = ['iverilog', '-g2012', '-s', 'tb', '-I', model.parent, '-o',
               view+'.vvp', *files, HERE/'pins.sv', library]
    if view == 'raw':
        errors = run(work, command, reject=True)
        (work/'raw.log').write_text(errors)
        missing = Counter(re.findall(r'Unknown module type: (\w+)', errors))
        require(missing == {'DCCA': 2, 'TRELLIS_RAMW': 514}, 'unexpected black boxes')
        return dict(missing=dict(missing), parameters=sorted(set(re.findall(r'parameter `(\w+)` not found', errors))))
    run(work, command)
    trace = run(work, ['vvp', view+'.vvp'])
    (work/(view+'.txt')).write_text(trace)
    return inspect(trace)


def prepare(work, compiler):
    work.mkdir(parents=True, exist_ok=False)
    _, args, data = route.inputs(work, 'mcu')
    model, runner, pnr, ids = route.setup(work, data['target'])
    ids['compiler'] = route.file_hash(compiler)
    board = work/'board.sv'
    board.write_bytes((HERE/'board.sv').read_bytes())
    with (work/'board.lpf').open('a') as stream:
        print('FREQUENCY NET "io_clk" 12.5 MHz;', file=stream)
    route.compile_xumi(work, args, compiler, 'mcu')
    require(ids['compiler'] == route.file_hash(compiler), 'compiler changed')
    synth = route.run_tool(work, 'yosys.log', ['yosys', '-p', SYNTH])
    require(synth == dict(exit=0, warnings=[]), 'synthesis warnings or failure')
    with ThreadPoolExecutor(max_workers=4) as pool:
        rtl = pool.submit(simulate, work, model, 'rtl')
        mapped = pool.submit(simulate, work, model, 'mapped')
        pnr_status = route.run_tool(work, 'run.log', runner + pnr + PNR)
        require(pnr_status == dict(exit=0, warnings=[]), 'routing warnings or failure')
        raw = pool.submit(simulate, work, model, 'raw')
        adapter = write_view(work)
        packed = pool.submit(simulate, work, model, 'packed')
        proof = dict(rtl=rtl.result(), mapped=mapped.result(), packed=packed.result())
        require(proof['rtl'] == proof['mapped'] == proof['packed'], 'simulation mismatch')
        return dict(tools=ids, simulation=proof, raw=raw.result(), adapter=adapter)


def elaborated(work, view):
    """Count only direct children of the board, excluding nested helper LUTs."""
    instances = Counter()
    board = None
    with (work/(view+'.vvp')).open() as stream:
        for line in stream:
            if '.scope module,' not in line:
                continue
            kind = line.split('"')[3]
            if kind == 'board':
                board = line.split()[0]
            elif board and line.endswith(', ' + board + ';\n'):
                instances[kind] += 1
    require(instances, 'cannot identify elaborated cells')
    return dict(instances)


def carry_probe(work, model):
    expected = [f'{i.bit_count():02b}' for i in range(8)]
    results = {}
    for name, library in [('original', model), ('corrected', work/'packed_cells.v')]:
        run(work, ['iverilog', '-g2012', '-s', 'probe', '-I', model.parent, '-o', 'probe.vvp',
                   HERE/'carry.sv', library])
        results[name] = run(work, ['vvp', 'probe.vvp']).splitlines()
    require(results['original'] == ['z'+s[1] for s in expected], 'unexpected original carry')
    require(results['corrected'] == expected, 'full adder probe failed')
    return results


def device(work, mapped, physical):
    settings = physical['settings']
    require([settings[k] for k in ('arch.type', 'arch.speed', 'arch.package', 'placer', 'router')]
            == ['lfe5u_85f', '6', 'CABGA381', 'heap', 'router1'], 'wrong device')
    report = json.loads((work/'report.json').read_bytes())
    rates = {'$glbnet$io_clk': 12.5, '$glbnet$sys_clk$TRELLIS_IO_IN': 25}
    require({k: v['constraint'] for k, v in report['fmax'].items()} == rates, 'clock constraints')
    periods = {}
    for path in report['critical_paths']:
        if path['from'] != path['to'] or path['from'] == '<async>':
            continue
        key = path['from'].removeprefix('posedge ')
        delay = round(sum(s['delay'] for s in path['path']) * 1000)
        slack = round(1e6/rates[key]) - delay
        require(slack >= 0 and report['fmax'][key]['achieved'] >= rates[key], key)
        periods[key] = dict(delay_ps=delay, slack_ps=slack)
    require(periods.keys() == rates.keys(), 'uncovered clocks')
    clocks = {physical['netnames'][key]['bits'][0]: key for key in rates}
    pins = {v['bits'][0]: k for k, v in physical['ports'].items()}
    ios = {}
    registers = Counter()
    cells = physical['cells']
    for c in cells.values():
        conn = c['connections']
        if c['type'] == 'TRELLIS_FF':
            require(c['parameters']['CLKMUX'] == 'CLK', 'unexpected inverted clock')
            registers[clocks[conn['CLK'][0]]] += 1
        if c['type'] == 'TRELLIS_IO':
            port = pins[conn['B'][0]]
            attrs = c['attributes']
            require(attrs['IO_TYPE'] == 'LVCMOS33', port)
            ios[port] = dict(site=attrs['LOC'], pull=attrs['PULLMODE'], direction=c['parameters']['DIR'])
    require({k: v['site'] for k, v in ios.items()} == PORTS, 'wrong package pins')
    require(ios['gpio']['pull'] == 'DOWN' and ios['gpio']['direction'] == 'BIDIR', 'GPIO')
    # The 12.5 MHz clock must originate at the toggling FF, with no clock stub.
    for d, ff_pin, lut_pin in [(mapped, 'Z', 'INIT'), (physical, 'F', 'INITVAL')]:
        ff = d['cells']['io_clk_TRELLIS_FF_Q']
        lut = d['cells']['io_clk_TRELLIS_FF_Q_DI_LUT4_Z']
        require(ff['type'] == 'TRELLIS_FF' and ff['parameters']['REGSET'] == 'RESET'
                and ff['parameters']['CEMUX'].strip() == '1'
                and ff['connections']['DI'] == lut['connections'][ff_pin]
                and ff['connections']['Q'] == lut['connections']['D'] == d['netnames']['io_clk']['bits']
                and lut['parameters'][lut_pin] == '0000000011111111', 'clock divider')
    require(cells['$gbuf$io_clk']['connections']['CLKI'] == physical['netnames']['io_clk']['bits']
            and cells['$gbuf$io_clk']['connections']['CLKO'] == physical['netnames']['$glbnet$io_clk']['bits']
            and cells['io_clk_TRELLIS_FF_Q']['connections']['CLK'] ==
            physical['netnames']['$glbnet$sys_clk$TRELLIS_IO_IN']['bits'], 'clock routing')
    used = {k: v['used'] for k, v in report['utilization'].items() if v['used']}
    require(used == counts(physical), 'device utilization mismatch')
    require(int(settings['route'], 2) == 1 and int(settings['place'], 2) == 1, 'unrouted')
    require(all(c['attributes'].get('NEXTPNR_BEL') for c in cells.values()), 'unplaced cell')
    require(mapped['cells']['io_clk_TRELLIS_FF_Q']['connections']['LSR'] == ['0']
            and not cells['io_clk_TRELLIS_FF_Q']['connections']['LSR'], 'unexpected divider reset')
    return dict(fmax=report['fmax'], same_domain=periods, io=ios, physical=used,
                registers=dict(registers), routed_switches=sum(
                    v['attributes'].get('ROUTING', '').count('->') for v in physical['netnames'].values()))


def finish(work, results):
    from .physical import check_memory

    mapped = json.loads((work/'mapped.json').read_bytes())['modules']['board']
    physical = json.loads((work/'physical.json').read_bytes())['modules']['top']
    project = json.loads((work/'project.json').read_bytes())
    require(project['cache'] == 'handoff' and not project['debug'] and project['uart_div'] == 25,
            'wrong firmware configuration')
    for image in project['images'].values():
        require(route.file_hash(work/image['path']) == image['sha256'], image['path'])
    tools = results['tools']
    model = Path(route.which('yosys')).resolve().parents[1]/'share/yosys/ecp5/cells_sim.v'
    tools['model_files'] = {k: route.file_hash(model.parent/k)
                            for k in ('cells_sim.v', 'cells_io.vh', 'cells_ff.vh')}
    tools['synth'] = SYNTH
    tools['pnr'] = ['--85k', '--package', 'CABGA381', '--speed', '6', '--seed', '41',
                    '--router', 'router1', '--placer', 'heap', *PNR]
    # No user-provided Verilog modules are accepted as device models.
    counts_in = counts(mapped)
    scope_info = counts_in.pop('$scopeinfo')
    require(all(not c['connections'] for c in mapped['cells'].values() if c['type'] == '$scopeinfo'),
            'connected scope metadata')
    require(set(counts_in) == PRIMITIVES and counts_in == elaborated(work, 'mapped'),
            'missing or unexpected behavior model')
    model_source = model.read_text()
    for name in PRIMITIVES | {'TRELLIS_COMB', 'LUT2'}:
        body = model_source.split('module '+name+'(', 1)
        if len(body) != 2:
            body = model_source.split('module '+name+' (', 1)
        require(len(body) == 2 and re.search(r'\b(assign|always)\b', body[1].split('endmodule')[0]),
                f'empty model: {name}')
    packed = elaborated(work, 'packed')
    expected = counts(physical)
    del expected['TRELLIS_RAMW'], expected['DCCA']
    expected['TRELLIS_COMB'] -= results['adapter']['RAMW_BLOCK']
    require(packed == expected, 'missing packed model')
    results.update(device=device(work, mapped, physical), memory=check_memory(mapped, physical),
                   carry=carry_probe(work, model), elaborated=dict(mapped=counts_in, packed=packed),
                   scope_metadata=scope_info, firmware=project['images'])
    files = ['board.sv', 'board.lpf', 'board.xumt', 'design.sv', 'project.json', 'map.json',
             'timing.json', 'mapped.json', 'mapped.v', 'physical.json', 'report.json',
             'device.cfg', 'packed.v', 'packed_cells.v']
    results['files'] = {k: route.file_hash(work/k) for k in files}
    results['probes'] = {k: route.file_hash(HERE/k) for k in ('carry.sv', 'pins.sv')}
    trace = (work/'packed.txt').read_text()
    require(inspect(trace) == results['simulation']['packed'], 'archived trace changed')
    results['runs'] = [[sum(1 for _ in group), row] for row, group in groupby(trace.splitlines()[:-1])]
    require(results['files']['board.sv'] == route.file_hash(HERE/'board.sv'),
            'wrapper changed')
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--compiler', type=Path, default=Path('target/release/xumi'))
    parser.add_argument('--work', type=Path, required=True, help='fresh output directory')
    args = parser.parse_args()
    work = args.work.resolve()
    result = finish(work, prepare(work, args.compiler.resolve(strict=True)))
    (work/'results.json').write_text(json.dumps(result, sort_keys=True, indent=2) + '\n')
    print(work/'results.json')


if __name__ == '__main__':
    main()
