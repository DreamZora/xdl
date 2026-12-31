"""Check a deep FIFO at the public pins and at the physical RAM write edge."""
import argparse
from collections import Counter, deque
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from experiments.stage33b.__main__ import run
from experiments.stage36a.audit import elaborated
from experiments.stage36a.oracle import require
from experiments.stage101.devices.boot import count
from experiments.stage119.device.__main__ import MODEL, timing
from experiments.stage119.device.pins import unpack
from experiments.stage132.device.pins import unpack_lanes
from experiments.stage132.physical.__main__ import route
from experiments.verified_system.check import INPUT, OUTPUT, cells

HERE = Path(__file__).resolve().parent
PORTS = dict(clk=1, rst=1, src_valid=1, src_data=16, dst_ready=1,
             src_ready=1, dst_valid=1, dst_data=16, used=9)


def stimulus():
    # rst, valid, ready. Source sequence advances only on acceptance.
    yield 1, 1, 1
    yield 0, 0, 1
    yield 0, 1, 1
    yield 0, 0, 1
    yield 0, 1, 0
    yield 0, 1, 1
    yield 0, 0, 1
    for _ in range(2):
        for _ in range(260):
            yield 0, 1, 0
        for i in range(336):
            yield 0, 1, int(i % 8 != 3)
        for _ in range(258):
            yield 0, 0, 1
    for _ in range(256):
        yield 0, 1, 0
    yield 1, 1, 1
    yield 0, 0, 1
    for _ in range(5):
        yield 0, 1, 0
    for _ in range(6):
        yield 0, 0, 1


def oracle(bypass):
    items = deque()
    accepted = written = popped = 0
    counts = Counter()
    rows = []
    for rst, vi, ro in stimulus():
        data = (0x8191 + 0xb52d * accepted) & 0xffff
        inputs = dict(rst=rst, src_valid=vi, src_data=data, dst_ready=ro)

        def observe():
            offered = items[0] if items else data if bypass and vi else None
            return dict(src_ready=int(len(items) != 256 or ro),
                        dst_valid=int(offered is not None), dst_data=offered or 0,
                        used=len(items))

        pre = observe()
        # The block prefetches the next address even on a reset edge.
        # Synchronous reset overrides the external read register, not the physical pins.
        read = (popped + int(bool(items) and ro)) % 256
        write = None
        if rst:
            counts['cancelled'] += len(items)
            items.clear()
            written = popped = 0
        else:
            push = vi and pre['src_ready']
            pop = ro and pre['dst_valid']
            immediate = push and pop and not items
            counts['accepted'] += push
            counts['delivered'] += pop
            counts['bypassed'] += immediate
            counts['blocked'] += vi and not push
            counts['full_replaced'] += push and pop and len(items) == 256
            accepted += push
            if pop and not immediate:
                items.popleft()
                popped += 1
            if push and not immediate:
                items.append(data)
                write = written % 256, data
                written += 1
                counts['writes'] += 1
        rows.append((inputs, pre if rows else None, observe(), write, read))
    require(not items and accepted == counts['delivered'] + counts['cancelled'], counts)
    require(counts['full_replaced'] and counts['writes'] > 1024, counts)
    return rows, dict(counts, cycles=len(rows))


def packed(row):
    return ''.join(f'{v:0{PORTS[k]}b}' for k, v in row.items())


def physical(step, probes, write, read):
    low, we, ce, mask, wa, enable, ra, data, high, stored = probes
    require((low, high, enable) == ('00', '11', '11'), (step, probes))
    if step > 1:
        require(int(ra, 2) == read, (step, 'prefetch', read, ra))
    require('0' in (we, ce) or (we, ce) == ('1', '1'), (step, 'write control', we, ce))
    effective = we == ce == '1' and mask != '1' * 16
    require(effective == bool(write), (step, 'enable', write, probes))
    if effective:
        require(mask == '0' * 16 and (int(wa, 2), unpack_lanes(data)) == write,
                (step, 'address or data', write, probes))
        require(unpack_lanes(stored) == write[1], (step, 'RAM contents', write, stored))


def simulate(work, name, rows, models=None, tile=None, fault=False):
    args = ['iverilog', '-g2012' if name.endswith('.sv') else '-g2005',
            '-DDUT=' + ('Chip' if tile else 'top' if name == 'routed.v' else 'probe'), '-s', 'tb', '-o', 'sim', name]
    if models:
        args.extend(['-DNO_ICE40_DEFAULT_ASSIGNMENTS', MODEL])
    if tile:
        args.append('-DTILE=' + tile)
    run(work, *args, HERE / 'bench.v', log=name + '.log')
    if models:
        got = elaborated(work / 'sim')
        require(got == models, (name, got, models))
    trace = run(work, 'vvp', 'sim').splitlines()
    for step, (row, observed) in enumerate(zip(rows, trace, strict=True), 1):
        _, pre, post, write, read = row
        before, *pins, after = observed.split()
        if step == 1:
            startup = before
        if tile and not fault:
            physical(step, pins, write, read)
        for phase, value, want in (('before', before, pre), ('after', after, post)):
            if want is not None and value != packed(want):
                if fault:
                    return dict(step=step, phase=phase, expected=packed(want), actual=value)
                raise ValueError((name, step, phase, packed(want), value))
    require(not fault, 'disabled write escaped comparison')
    return dict(before_reset=startup, checks=2 * len(rows) - 1)


def placement(work, rows):
    names = [k if w == 1 else f'{k}[{i}]' for k, w in PORTS.items() for i in range(w)]
    (work / 'bank.pcf').write_text(''.join(
        f'set_io {k} {p}\n' for k, p in zip(names, (INPUT + OUTPUT)[:len(names)], strict=True)))
    placed = route(work)
    counters = count(placed)
    require(counters['SB_IO'] == len(names) and counters['ICESTORM_RAM'] == 1, counters)
    site, = [c['attributes']['NEXTPNR_BEL'] for c in placed.values() if c['type'] == 'ICESTORM_RAM']
    routed = simulate(work, 'routed.v', rows, dict(counters, top=1, SB_RAM40_4K=1))
    tile, = unpack(work, [site])
    chip = (work / 'chip.v').read_text()
    models = {'SB_RAM40_4K': 1}
    decoded = simulate(work, 'chip.v', rows, models, tile)
    bad, changes = re.subn(r"\.WCLKE\([^)]*\)", ".WCLKE(1'b0)", chip)
    require(changes == 1, changes)
    (work / 'bad.v').write_text(bad)
    fault = simulate(work, 'bad.v', rows, models, tile, fault=True)
    require((fault['step'], fault['phase']) == (9, 'after'), fault)
    return dict(site=site, cells=counters, routed=routed, decoded=decoded, fault=fault, **timing(work))


def exercise(work, compiler, root, fmt, empty):
    source = (HERE.parent / 'probe.xum').read_text()
    if (root / 'std/stream.xum').is_file():
        source = source.replace('import trial.queue', 'import std.stream as queue')
    (work / 'probe.xum').write_text(source)
    command = [compiler, 'probe.xum', '--library-root', root, '-P', 'D=256', '-P', 'W=16',
               '-P', 'MODE=4', '-P', f'EMPTY={empty}', '-P', 'FULL=1']
    rows, totals = oracle(empty == 2)
    (work / 'stimulus.txt').write_text(''.join(packed(r[0]) + '\n' for r in rows))
    samples = [dict(inputs=i, expect=post, **({'before': pre} if pre else {}))
               for i, pre, post, _, _ in rows]
    (work / 'rows.jsonl').write_text(''.join(json.dumps(s) + '\n' for s in samples))
    trace = run(work, *command, '--sim', 'rows.jsonl').splitlines()
    require(len(trace) == len(rows) + 1 and json.loads(trace[-1])['checked'] == len(rows), 'sim')
    run(work, *command, '--emit', fmt, '-o', 'probe.' + fmt)
    reader = 'read_rtlil' if fmt == 'rtlil' else 'read_verilog -sv'
    if fmt == 'sv':
        run(work, 'iverilog', '-g2012', '-s', 'probe', '-tnull', 'probe.sv')
    else:
        run(work, 'yosys', '-qp', 'read_rtlil probe.rtlil; hierarchy -check -top probe; '
            'check -assert; write_verilog -noattr raw.v')
    raw = simulate(work, 'probe.sv' if fmt == 'sv' else 'raw.v', rows)
    run(work, 'yosys', '-qp', f'{reader} probe.{fmt}; synth_ice40 -top probe -device hx -nocarry '
        '-json mapped.json; check -assert; write_verilog -noattr mapped.v')
    counters = count(cells(work / 'mapped.json', 'probe'))
    require(counters['SB_RAM40_4K'] == 1, (fmt, counters))
    mapped = simulate(work, 'mapped.v', rows, dict(counters, probe=1))
    return dict(format=fmt, empty=empty, traffic=totals, raw=raw, mapped=mapped,
                cells=counters, physical=placement(work, rows))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('compiler', type=Path)
    parser.add_argument('--library-root', type=Path, default=HERE.parent / 'lib')
    parser.add_argument('--format', choices=('sv', 'rtlil'), default='sv')
    args = parser.parse_args()
    for mode in (1, 2):
        with TemporaryDirectory() as tmp:
            print(json.dumps(exercise(Path(tmp), args.compiler.resolve(),
                                      args.library_root.resolve(), args.format, mode)))
