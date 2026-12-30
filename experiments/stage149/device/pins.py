"""Read back every RAM's physical enable, mask, address and active word."""
from experiments.stage33b.__main__ import run
from experiments.stage36a.audit import elaborated
from experiments.stage36a.oracle import require
from experiments.stage39c.hardware import pack
from experiments.stage66replay import packed
from experiments.stage119.device.__main__ import MODEL
from experiments.stage119.device.pins import PINS
from experiments.stage138.device.__main__ import OUTPUTS, accepted
from experiments.stage138hold.physical import probe_bench


def operation(row, policy, bank):
    if policy != 'banked':
        return accepted(row, bank if policy == 'parallel' else None)
    writes = []
    for writer in (0, 1):
        if update := accepted(row, writer):
            row_index, data, enabled = update
            if row_index % 2 == bank:
                writes.append((row_index // 2, data, enabled))
    require(len(writes) <= 1, ('bank oversubscribed', bank, row))
    return writes[0] if writes else None


def check(work, rows, probes, policy):
    (work / 'bench.v').write_text(probe_bench('Chip', [tile for _, tile in probes.values()]))
    run(work, 'iverilog', '-g2005', '-DNO_ICE40_DEFAULT_ASSIGNMENTS', '-s', 'tb',
        '-o', 'check', 'chip.v', MODEL, 'bench.v', log='chip.warnings')
    require(elaborated(work / 'check') == {'SB_RAM40_4K': len(probes)}, 'RAM inventory')
    trace = run(work, 'vvp', 'check')
    (work / 'chip.trace').write_text(trace)
    lines = iter(trace.splitlines())
    depth = 128 if policy == 'banked' else 256
    calendar = list(range(2, 2*len(rows)+1, 2))
    ledgers = {name: dict(edges=calendar, sampled_edges=calendar, latency=1, depth=depth,
                          width=16, accepted=[], observed=[]) for name in probes}
    at_reset = 0
    for event, row in zip(calendar, rows, strict=True):
        inp = row['inputs']
        expected = {}
        for name, ((bank, reader), tile) in probes.items():
            pins = dict(zip((*PINS, 'old'), next(lines).split(), strict=True))
            enabled = int(not inp['rst']) & (inp['re'] >> reader)
            addr = (inp['ra'] >> (9 * reader + 1)) & 255
            if policy == 'banked':
                enabled &= int(addr % 2 == bank)
                addr //= 2
            require(pins['WE'] == pins['RE'] == '1'
                    and (int(pins['RCLKE'], 2), int(pins['RADDR'], 2)) == (enabled, addr),
                    (tile, event, 'read', pins, enabled, addr))
            ledger = ledgers[name]
            if op := operation(row, policy, bank):
                ledger['accepted'].append([event, *op])
            require(pins['WCLKE'] in ('0', '1'), (tile, event, 'unknown strobe'))
            expected[tile] = pins['old']
            if pins['WCLKE'] == '1':
                addr, raw, mask = (int(pins[k], 2) for k in ('WADDR', 'WDATA', 'MASK'))
                ledger['observed'].append([event, addr, packed(raw), packed(mask ^ 65535)])
                expected[tile] = f"{(int(pins['old'], 2) & mask) | (raw & ~mask):016b}"
                at_reset += inp['rst']
        if row['before'] is not None:
            require(next(lines) == 'before ' + pack(OUTPUTS, row['before']), (event, 'before'))
        for tile, want in expected.items():
            got = next(lines)
            require(got == want, (tile, event, 'changed word', got, want))
        require(next(lines) == 'after ' + pack(OUTPUTS, row['after']), (event, 'after'))
    require(not list(lines), 'trailing RAM observations')
    return ledgers, at_reset
