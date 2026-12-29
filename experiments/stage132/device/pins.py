"""Replay all outputs and compare accepted byte writes with decoded RAM pins."""
from pathlib import Path
import re

from experiments.stage33b.__main__ import run
from experiments.stage36a.audit import elaborated
from experiments.stage36a.oracle import require
from experiments.verified_system.check import INPUT, OUTPUT

WIDTHS = dict(wc=1, wrst=1, we=1, wa=9, wd=8, mask=8, rc=1, rrst=1, re=1, ra=8)
PINS = "WCLK WE WCLKE WADDR WDATA MASK RCLK RE RCLKE RADDR".split()
TOP = 'dual_capture'


def prepare(work, rows):
    names = [key if w == 1 else f'{key}[{i}]'
             for key, w in dict(WIDTHS, q=16).items() for i in range(w)]
    board = zip(names, (INPUT + OUTPUT)[:len(names)], strict=True)
    (work/'board.pcf').write_text(''.join(f'set_io {k} {pin}\n' for k, pin in board))
    (work/'stimulus.txt').write_text(''.join(
        ''.join(f"{r['inputs'][key]:0{w}b}" for key, w in WIDTHS.items()) + '\n'
        for r in rows))
    return len(names)


def unpack(work, site):
    run(work, 'icepack', 'pins.asc', 'pins.bin')
    run(work, 'iceunpack', 'pins.bin', 'chip.asc')
    run(work, 'icepack', 'chip.asc', 'chip.bin')
    require((work/'pins.bin').read_bytes() == (work/'chip.bin').read_bytes(), 'bitstream drift')
    chip = run(work, 'icebox_vlog', '-D', '-d', 'ct256', '-c', '-p', 'board.pcf',
               '-n', 'Chip', 'chip.asc')
    (work/'chip.v').write_text(chip)
    tile = 'ram40_' + '_'.join(re.findall(r'\d+', site))
    require(re.findall(r'\) (ram40_\d+_\d+) \(', chip) == [tile], 'wrong physical location')
    for pin in ('WCLK(wc)', 'RCLK(rc)', 'READ_MODE(0)', 'WRITE_MODE(0)'):
        require(chip.count('.' + pin) == 1, f'incorrect decoded {pin}')
    return tile


def simulate(work, name, rows, model=None, counts=None, tile=None, *, clock_fault=False):
    mode = '-g2012' if name.endswith('.sv') else '-g2005'
    files = [name]
    if model:
        files.extend(['-DNO_ICE40_DEFAULT_ASSIGNMENTS', model])
    else:
        run(work, 'iverilog', mode, '-s', TOP, '-tnull', name)
    if tile:
        files.append('-DTILE=' + tile)
    dut = 'Chip' if tile else TOP
    run(work, 'iverilog', mode, '-DDUT=' + dut, '-s', 'tb', '-o', 'run.vvp',
        *files, Path(__file__).with_name('bench.v'), log=name + '.warnings')
    if counts is not None:
        found = elaborated(work/'run.vvp')
        require(found == counts, (name, 'model inventory', found, counts))
    trace = run(work, 'vvp', 'run.vvp')
    (work/(name + '.trace')).write_text(trace)
    lines = trace.splitlines()
    require(lines.pop() == f'END {len(rows)}', 'incomplete trace')
    probes = []
    for step, (line, row) in enumerate(zip(lines, rows, strict=True), 1):
        index, bits, *pins = line.split()
        require(int(index) == step, line)
        expected = row['expect']['q']
        if expected is not None and bits != f'{expected:016b}':
            if clock_fault:
                return dict(event=step, expected=expected, actual=bits)
            raise ValueError((name, step, row, bits))
        if tile:
            probes.append(dict(zip(PINS, pins, strict=True)))
    require(not clock_fault, 'wrong write clock escaped comparison')
    result = dict(checked=len(rows)-1, before_reset=lines[0].split()[1])
    if tile:
        result.update(check_ram(rows, probes))
    return result


def unpack_lanes(bits):
    # 256x16 physical lane numbers are bit-reversed (ice40/brams_map.v).
    return sum(int(bits[15 - int(f'{i:04b}'[::-1], 2)]) << i for i in range(16))


def check_ram(rows, probes):
    writes = reads = 0
    for i, (row, pins) in enumerate(zip(rows, probes, strict=True)):
        p = row['inputs']
        require((pins['WCLK'], pins['RCLK']) == (str(p['wc']), str(p['rc'])),
                (i+1, 'RAM clocks', pins))
        if not (p['wc'] or p['rc']):
            continue
        before = probes[i-1]
        expected = None
        if p['wc'] and p['we'] and not p['wrst'] and p['mask']:
            shift = 8*(p['wa'] % 2)
            expected = p['wa']//2, p['mask'] << shift, (p['wd'] & p['mask']) << shift
        actual = None
        if p['wc']:
            require(before['WE'] == '1' and before['WCLKE'] == str(int(expected is not None)),
                    (i+1, 'write enable', before))
            if before['WCLKE'] == '1':
                mask = unpack_lanes(before['MASK']) ^ 0xffff
                if mask:
                    actual = (int(before['WADDR'], 2), mask, unpack_lanes(before['WDATA']) & mask)
                    writes += 1
        require(actual == expected, (i+1, 'physical write', expected, actual))
        if p['rc']:
            require(before['RE'] == '1' and before['RCLKE'] == str(p['re']), (i+1, before))
            if p['re']:
                require(int(before['RADDR'], 2) == p['ra'], (i+1, 'read row', before))
                require(actual is None or actual[0] != p['ra'], 'physical overlap')
                reads += 1
    return dict(tile_writes=writes, tile_reads=reads)
