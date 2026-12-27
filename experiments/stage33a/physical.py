"""Narrow nextpnr 0.9-3 packed ECP5 to Yosys 0.52 digital cell view."""

from collections import Counter
import json


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def ram_init(value):
    # Physical LUT order is DCBA, while the library reads {A,C,B,D}.
    return ''.join(value[(i & 6) | (i >> 3) | ((i & 1) << 3)] for i in range(16))


def write_view(work):
    design = json.loads((work/'physical.json').read_bytes())['modules']['top']
    ports = {v['bits'][0]: k for k, v in design['ports'].items()}
    wires = {b for c in design['cells'].values() for bits in c['connections'].values() for b in bits}
    names = {b: f'n{b}' for b in wires} | ports
    lines = ['module board(' + ', '.join(v['direction'] + ' ' + k for k, v in design['ports'].items()) + ');',
             'wire ' + ', '.join(names[b] for b in sorted(wires - ports.keys())) + ';']
    count = Counter()
    for index, (key, cell) in enumerate(design['cells'].items()):
        kind = cell['type']
        p = cell['parameters'].copy()
        wires = cell['connections']
        require(all(len(bits) <= 1 for bits in wires.values()), key)
        c = {k: names[v[0]] for k, v in wires.items() if v}
        if kind == 'DCCA':
            require(not p and set(c) == {'CLKI', 'CLKO'}, key)
            lines.append(f"assign {c['CLKO']} = {c['CLKI']};")
            count['DCCA ungated'] += 1
            continue
        if kind == 'TRELLIS_RAMW':
            require(not p and all(letter + '0' in c for letter in 'ABCD'), key)
            for prefix, pins in [('WADO', 'DBCA'), ('WDO', 'CADB')]:
                for i, pin in enumerate(pins):
                    src = pin + ('0' if prefix == 'WADO' else '1')
                    data = c.pop(src, "1'bx")
                    lines.append(f"assign {c.pop(prefix + str(i))} = {data};")
            require(not c, key)
            count['RAMW wiring'] += 1
            continue
        if kind == 'TRELLIS_IO':
            for k in ('DATAMUX_MDDR', 'DATAMUX_ODDR'):
                require(p.pop(k, 'PADDO') == 'PADDO', key)
            require(set(c) == {'INPUT': {'B', 'O'}, 'OUTPUT': {'B', 'I'},
                                'BIDIR': {'B', 'I', 'O', 'T'}}[p['DIR']], key)
            if p['DIR'] == 'OUTPUT':
                c['T'] = "1'b0"
            count[kind] += 1
        elif kind == 'TRELLIS_FF':
            require(p['CLKMUX'] == 'CLK' and p['LSRMUX'] == 'LSR'
                    and p['CEMUX'].strip() in ('CE', '1')
                    and ('CE' in c) == (p['CEMUX'].strip() == 'CE'), key)
            if 'LSR' not in c:
                # nextpnr removes the disabled reset. Check its mapped value in
                # device() and avoid relying on the simulator treating Z as false.
                require(key == 'io_clk_TRELLIS_FF_Q', key)
                c['LSR'] = "1'b0"
            sd = p.pop('SD').strip()
            require((sd, 'DI' in c, 'M' in c) in [('1', True, False), ('0', False, True)], key)
            if sd == '0':
                c['DI'] = c.pop('M')
            count['FF ' + ('DI' if sd == '1' else 'M')] += 1
        elif kind == 'TRELLIS_COMB':
            mode = p.get('MODE', 'LOGIC')
            count[mode] += 1
            if mode == 'RAMW_BLOCK':
                require(not c, key)
                continue
            require(mode in ('LOGIC', 'CCU2', 'DPRAM'), key)
            if mode == 'DPRAM':
                require(p.pop('WCKMUX') == 'WCK' and p['WREMUX'] == 'WRE', key)
                p['INITVAL'] = ram_init(p['INITVAL'])
            else:
                for pin in 'ABCD':
                    c.setdefault(pin, "1'b1")
                if mode == 'CCU2':
                    c.setdefault('FCI', "1'b0")
            require(('FXA' in c) == ('FXB' in c), key)
            if 'FXA' in c:
                require('FXB' in c and 'F1' not in c, key)
                p['IS_Z1'] = '1'
        else:
            raise ValueError(kind)
        params = []
        for k, v in p.items():
            encoded = f"{len(v)}'b{v}" if k in ('INITVAL', 'IS_Z1') else json.dumps(v.strip())
            params.append(f'.{k}({encoded})')
        pins = ', '.join(f'.{k}({v})' for k, v in c.items())
        lines.append(f"{kind} #({', '.join(params)}) u{index} ({pins});")
    (work/'packed.v').write_text('\n'.join([*lines, 'endmodule', '']))
    return dict(count)


def check_memory(mapped, physical):
    """Check the wiring permutation independently against all mapped aliases."""
    names = {k: v['bits'][0] for k, v in physical['netnames'].items()}
    aliases = {'0': {names['$PACKER_GND_NET']}, '1': {names['$PACKER_VCC_NET']}}
    for key, desc in mapped['netnames'].items():
        bits = desc['bits']
        for i, bit in enumerate(bits):
            name = key + (f'[{i}]' if len(bits) > 1 else '')
            if name in names:
                aliases.setdefault(bit, set()).add(names[name])
    cells = physical['cells']
    loads = {b for cell in cells.values() for pin, bits in cell['connections'].items()
             if cell['port_directions'].get(pin) == 'input' for b in bits}
    memories = inactive = 0
    for key, cell in mapped['cells'].items():
        if cell['type'] != 'TRELLIS_DPR16X4':
            continue
        memories += 1
        w = cells[key+'$RAMW_SLICE']['connections']
        for i in range(4):
            lut = cells[key+'$DPRAM_COMB'+str(i)]
            require(lut['parameters']['MODE'] == 'DPRAM', key)
            c = lut['connections']
            for index in range(4):
                require(c['WAD'+str(index)] == w['WADO'+str(index)], key)
            require(c['WD'] == w['WDO'+str(i)], key)
            init = cell['parameters']['INITVAL'][3-i::4].replace('x', '0')
            require(init == ram_init(lut['parameters']['INITVAL']), key)
            for pin, conn in [('WAD', w['DBCA'[i]+'0']), ('RAD', c['DBCA'[i]]),
                              ('DI', w['CADB'[i]+'1']), ('DO', c['F'])]:
                source = cell['connections'][pin][i]
                if pin == 'DI' and not conn:
                    require(source == 'x' and c['F'][0] not in loads, key)
                    inactive += 1
                else:
                    require(conn[0] in aliases[source], key)
    require(memories == sum(c['type'] == 'TRELLIS_RAMW' for c in cells.values()), 'RAM count')
    return dict(memories=memories, lanes=memories*4, unused_lanes=inactive)
