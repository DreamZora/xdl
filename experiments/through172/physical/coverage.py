"""Count live LC timing checks and trace each Xumi two-stage level synchronizer."""
from collections import Counter
import re

from experiments.stage78lang import require


def endpoints(placed, report, sdf):
    cells, nets = placed['cells'], placed['netnames']
    clock_pins = {x['bits'][0]: n for n, x in nets.items()
                  if n.endswith(('$SB_IO_IN', '$SB_IO_IN_$glb_clk'))}
    gb = Counter(n.rsplit('$glb_', 1)[-1] for n, c in cells.items() if c['type'] == 'SB_GB')
    timing = {(arc['cell'], arc['port'], arc['event'])
              for net in report['detailed_net_timings'] for arc in net['endpoints']}
    require('(TIMESCALE 1ps)' in sdf, 'SDF units')
    sdf = sdf.replace('\\', '')
    blocks = {}
    for block in sdf.split('(CELL\n'):
        if '(CELLTYPE "ICESTORM_LC")' in block:
            blocks[re.search(r'\(INSTANCE (\S+)\)', block)[1]] = block
    flops, sources, uses = {}, {}, {}
    counts = Counter()
    inputs = 0
    zero_hold = 0
    constants, tied = {}, {}
    # An unregistered LUT with no inputs drives INIT[0] and has no launch event.
    # Identify it from the placed connections, not from a synthetic VCC name.
    for name, cell in cells.items():
        wires = cell['connections']
        if (cell['type'] == 'ICESTORM_LC' and cell['parameters']['DFF_ENABLE'] == '0'
                and cell['parameters']['CARRY_ENABLE'] == '0' and wires['O']
                and not any(wires[f'I{i}'] for i in range(4))):
            constants[wires['O'][0]] = name, int(cell['parameters']['LUT_INIT'], 2) & 1
    for name, cell in cells.items():
        if cell['type'] != 'ICESTORM_LC' or cell['parameters']['DFF_ENABLE'] != '1':
            continue
        wires = cell['connections']
        clock = clock_pins[wires['CLK'][0]]
        counts[clock.split('$')[0]] += 1
        require(cell['parameters']['NEG_CLK'] == '0', (name, 'unexpected falling edge'))
        flops[name] = clock
        block = blocks[name]
        checks = [line.strip() for line in block.splitlines() if '(SETUPHOLD ' in line]
        if wires['O']:
            sources[wires['O'][0]] = name
            require('(IOPATH CLK O ' in block, (name, 'missing clock-to-Q arc'))
        for pin in ('CEN', 'SR', 'I0', 'I1', 'I2', 'I3'):
            link = wires[pin]
            if not link or not isinstance(link[0], int):
                continue
            inputs += 1
            if link[0] in constants:
                driver, value = constants[link[0]]
                require(sdf.count(f'(INTERCONNECT {driver}/O {name}/{pin} ') == 1,
                        (name, pin, 'missing constant interconnect'))
                tied[f'{name}/{pin}'] = dict(source=driver, value=value)
            else:
                require((name, pin, 'posedge '+clock) in timing, (name, pin, 'missing endpoint'))
            for edge in ('posedge', 'negedge'):
                arc = f'(SETUPHOLD ({edge} {pin}) (posedge CLK)'
                match = [line for line in checks if line.startswith(arc)]
                require(len(match) == 1, (name, 'missing or repeated '+arc))
                zero_hold += match[0].endswith(' (0:0:0))')
            if pin.startswith('I'):
                uses.setdefault(link[0], []).append(name)

    crossings = []
    for net, record in nets.items():
        if not net.endswith('$meta'):
            continue
        bit = record['bits'][0]
        first = sources[bit]
        wires = cells[first]['connections']
        launch, = [sources[wire[0]] for p, wire in wires.items() if p.startswith('I') and wire]
        second, = uses[bit]
        require(flops[first] == flops[second] != flops[launch], (net, 'wrong synchronizer clocks'))
        for driver, capture in ((launch, first), (first, second)):
            require(any(path['driver'] == driver and path['event'] == 'posedge '+flops[driver]
                        and any(arc['cell'] == capture and arc['event'] == 'posedge '+flops[capture]
                                for arc in path['endpoints'])
                        for path in report['detailed_net_timings']), (net, driver, capture))
        crossings.append(net)
    result = dict(ff_by_clock=counts, buffers=gb, checked_pins=inputs,
                  zero_hold_arcs=zero_hold, synchronizers=sorted(crossings))
    if tied:
        result['constant_inputs'] = tied
    return result
