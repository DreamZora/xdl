"""Compare two physical coefficient banks with the independent stage 153 trace."""
import json
from pathlib import Path
import re
import sys

from experiments.stage78lang import require

BANKS = ['tap$gen$0.coeff.0.0', 'tap$gen$1.coeff.0.0']
CLK = 'clk$SB_IO_IN_$glb_clk'
EDGE = 'posedge ' + CLK


def fixtures(root):
    events, pins = [], []
    for line in (root / 'device.jsonl').read_text().splitlines():
        row = json.loads(line)
        for clk, key in enumerate(('before', 'expect')):
            item = dict(inputs=dict(clk=clk, **row['inputs']))
            if key in row:
                item['expect'] = row[key]
            events.append(json.dumps(item))
        before = row.get('before', {'total': 0, 'valid': 0})
        values = [row['inputs'][p] for p in ('rst', 'take', 'load', 'lane', 'addr', 'weight', 'sample')]
        for side in (before, row['expect']):
            values.extend([side['total'], side['valid']])
        pins.append(' '.join(map(str, values)))
    require(len(pins) == 614, 'expected stage 153 device trace')
    (root / 'events.jsonl').write_text('\n'.join(events) + '\n')
    (root / 'samples.txt').write_text('\n'.join(pins) + '\n')


def dsp_bank(module, dsp):
    pins = dsp['connections']
    names = module['netnames']
    require(pins['B'] == names['tap$gen$0.saved']['bits'] + ['0'] * 12, 'sample input')
    matches = [k for k in range(2) if pins['A'] == names[f'tap$gen${k}.word']['bits'] + ['0'] * 8]
    require(len(matches) == 1, 'coefficient input')
    return matches[0]


def mapped(root):
    design = json.loads((root / 'mapped/mapped.json').read_bytes())
    module = design['modules']['correlator']
    data = json.loads((root / 'mapped/report.json').read_bytes())
    for op, width, line, file in [('ram', 8, 12, 'bank.xdl'), ('product', 12, 9, 'mac.xdl')]:
        rows = data['operations'][op]
        require(len(rows) == 2 and len(data['matches'][op]) == 2, op)
        for item in rows:
            require(Path(item['source']).name == file and item['at']['line'] == line, item)
        require(all(v['live_bits'] == width for v in data['matches'][op].values()), op)
    # The write monitor samples the shared nets once and both clock enables.
    zero, one = [module['cells'][b]['connections'] for b in BANKS]
    for pin in ('WADDR', 'WDATA'):
        require(zero[pin] == one[pin], pin)
    for bank in (zero, one):
        require(bank['RE'] == bank['WE'] == ['1'], 'fixed enables')
        require(bank['WADDR'][7] == '0' and bank['WADDR'][9:] == ['0', '0'], 'address range')
    products = [(dsp_bank(module, c), name, c['connections']) for name, c in module['cells'].items()
                if c['type'] == 'SB_MAC16']
    require(sorted(p[0] for p in products) == [0, 1], 'two distinct banks')
    # Use the checked name-to-operand correspondence, not the cell iteration order.
    (root / 'products.vh').write_text(''.join(
        f'wire [31:0] product{k} = dut.\\{name} .O;\n' for k, name, _ in products))
    left, right = [c for _, _, c in products]
    left['A'], right['A'] = right['A'], left['A']
    (root / 'swapped.json').write_text(json.dumps(design))


def route(root):
    design = json.loads((root / 'routed.json').read_bytes())
    m = design['modules']['top']
    cells = m['cells']
    mapped = json.loads((root / 'mapped/mapped.json').read_bytes())['modules']['correlator']
    rep = json.loads((root / 'timing.json').read_bytes())
    locs = [cell['attributes']['NEXTPNR_BEL'] for cell in cells.values() if cell['type'] == 'SB_IO']
    require(len(set(locs)) == len(locs) == 38, 'physical pins')
    require(m['settings']['arch.package'] == 'sg48' and m['settings']['arch.type'] == 'up5k',
            'wrong device')
    endpoint_pins = {f'WADDR_{i}' for i in (*range(7), 8)} | {'WCLKE'}
    endpoint_pins.update(f'WDATA_{i}' for i in range(0, 16, 2))
    read_pins = {f'RADDR_{i}' for i in (*range(7), 8)} | {'RCLKE'}
    ram = {name + '_RAM' for name in BANKS}
    require({k for k, c in cells.items() if c['type'] == 'ICESTORM_RAM'} == ram, 'RAM identities')
    for name in ram:
        block = cells[name]
        for key in ['READ_MODE', 'WRITE_MODE']:
            require(block['parameters'][key] == '01', name)
        for key in ['RCLK', 'WCLK']:
            require(block['connections'][key] == m['netnames'][CLK]['bits'], (name, key))
        needed = endpoint_pins | read_pins
        for net in rep['detailed_net_timings']:
            for p in net['endpoints']:
                if p['cell'] != name:
                    continue
                pin = p['port']
                needed.remove(pin)
                require(p['event'] == EDGE and net['event'] == ('<async>' if pin in read_pins else EDGE), p)
                source = cells[net['driver']]['connections'][net['port']]
                require(len(source) == 1 and source == block['connections'][pin] and
                        0 <= p['delay'][0] <= p['delay'][1], p)
        require(not needed, (name, needed))
    blocks = {}
    for name, dsp in cells.items():
        if dsp['type'] != 'ICESTORM_DSP':
            continue
        original = mapped['cells'][name.removesuffix('_DSP')]
        k = dsp_bank(mapped, original)
        blocks[name] = k
        pins = dsp['connections']
        for p, count, signal in [('A', 8, f'tap$gen${k}.word'), ('B', 4, 'tap$gen$0.sample_out')]:
            for i in range(count):
                require(pins[f'{p}_{i}'] == m['netnames'][f'{signal}[{i}]']['bits'], (name, p, i))
            for i in range(count, 16):
                require(not pins[f'{p}_{i}'] and original['connections'][p][i] == '0', (name, p, i))
        # Only the simulation export restores B[7:4] for the eight-pin adapter.
        for i in range(4, 8):
            pins[f'B_{i}'] = ['0']
        live = {net['port'] for net in rep['detailed_net_timings'] if net['driver'] == name
                and net['event'] == EDGE and net['endpoints']}
        require(live == {f'O_{i}' for i in range(12)}, live)
    require(sorted(blocks.values()) == [0, 1], blocks)
    (root / 'model.json').write_text(json.dumps(design))
    sdf = (root / 'timing.sdf').read_text()
    for name in blocks:
        prefix = '(INSTANCE ' + name.replace('$', r'\$') + ')'
        section = sdf.split(prefix, 1)[1].split('(CELLTYPE', 1)[0]
        arcs = [(a, int(y)) for a, y in re.findall(r'\(IOPATH ([AB]_\d+) O_(\d+) ', section)
                if int(y) < 12]
        # The IceStorm model pairs adjacent B input arcs.
        required = {(f'A_{i}', j) for i in range(8) for j in range(i, 12)}
        required |= {(f'B_{i}', j) for i in range(4) for j in range(i//2 * 2, 12)}
        require(set(arcs) == required and len(arcs) == 112, name)
    path, = [entry['path'] for entry in rep['critical_paths'] if entry['from'] == entry['to'] == EDGE]
    require(path[0]['type'] == 'clk-to-q' and path[-1]['type'] == 'setup', 'incomplete path')
    for part, following in zip(path, path[1:]):
        require(part['to'] == following['from'], 'disconnected path')
        if part['type'] == 'routing':
            source, sink = part['from'], part['to']
            net = cells[source['cell']]['connections'][source['port']]
            require(len(net) == 1 and net == cells[sink['cell']]['connections'][sink['port']],
                    (source, sink))
    total = sum(round(part['delay'] * 1000) for part in path)
    freq = rep['fmax'][CLK]
    require(freq['constraint'] == 20 and abs(1e6 / freq['achieved'] - total) < 1 and total < 50000, freq)
    hard, = [part for part in path if part['type'] == 'logic' and part['from']['cell'] in blocks]
    lane = blocks[hard['from']['cell']]
    info = rep['utilization']
    print(f"RAM sinks={len(ram)*26} DSP arcs={len(blocks)*112} IO={len(locs)} "
          f"LC={info['ICESTORM_LC']['used']} GB={info['SB_GB']['used']} "
          f"critical={total}ps bank={lane} path={hard['from']['port']}->{hard['to']['port']}")


if __name__ == '__main__':
    actions = {'fixtures': fixtures, 'mapped': mapped, 'route': route}
    actions[sys.argv[1]](Path(sys.argv[2]))
