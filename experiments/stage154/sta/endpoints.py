"""An independent register-equation inventory for the dual-channel example."""
import json
from pathlib import Path
import sys

from experiments.stage78lang import require

TX, RX = 'emit_clk', 'read_clk'
CORNERS = ['fast_1p32V_m40C', 'typ_1p20V_25C', 'slow_1p08V_125C']


def inventory():
    # Timing budgets in ps, independent of SDC emission and path enumeration.
    clocks = {}
    data = {
        'emit_rst': (TX, 90, 210), 'read_rst': (RX, 120, 240),
        'offer_a': (TX, 100, 200), 'offer_b': (TX, 110, 220),
        'take_a': (RX, 130, 230), 'take_b': (RX, 140, 250),
        'space_a': (TX, -50, 150), 'space_b': (TX, -60, 160),
        'valid_a': (RX, -70, 170), 'valid_b': (RX, -80, 180),
    }
    sources, chains = {}, {}
    for lane, inst in [('a', 'left'), ('b', 'right')]:
        req, ack, arr, conf, first, back = [
            f'two_lane.{inst}.{name}[0]' for name in
            ('req', 'ack', 'arrived', 'confirmed', 'xumi$arrived$meta', 'xumi$confirmed$meta')
        ]
        clocks.update({req: TX, ack: RX, arr: RX, conf: TX, first: RX, back: TX})
        chains[arr[:-3]] = [req, first, arr]
        chains[conf[:-3]] = [ack, back, conf]
        sources[req] = [req, conf, f'offer_{lane}']
        sources[ack] = [ack, arr, f'take_{lane}']
        sources[first], sources[arr] = [req], [first]
        sources[back], sources[conf] = [ack], [back]
        sources[f'space_{lane}'] = [req, conf]
        sources[f'valid_{lane}'] = [ack, arr]
    # Every lower bit can carry into this bit. Both grants enable the increment.
    controls = [*sources['valid_a'], *sources['valid_b'], 'take_a', 'take_b']
    for i in range(4):
        output, reg = f'pairs[{i}]', f'two_lane.joined[{i}]'
        data[output] = (RX, -10, 200)
        clocks[reg] = RX
        controls.append(reg)
        sources[reg], sources[output] = controls.copy(), [reg]
    for reg, clock in clocks.items():
        sources[reg].append('emit_rst' if clock == TX else 'read_rst')
    pairs = {(a, b) for b in sources for a in sources[b]}
    require(len(pairs) == 82, pairs)
    return clocks, data, chains, pairs


def check(report, waive, swapped):
    clocks, data, chains, pairs = inventory()
    require(report['status'] == 'met' and set(report['views']) == set(CORNERS), 'incomplete STA')
    require(set(report['ports']) == data.keys(), 'wrong port inventory')
    for name, (clock, low, high) in data.items():
        port = report['ports'][name]
        require((port['clock'], port['min'], port['max']) == (clock, low*1000, high*1000), name)
    mapped = report['resources']
    require(mapped['registers'] == len(clocks), 'register count')
    regs = {cell: entry['signal'] for cell, (entry,) in mapped['aliases'].items()}
    require(sorted(regs.values()) == sorted(clocks), 'register aliases')
    for cell, name in regs.items():
        clock = clocks[name]
        require(mapped['register_clocks'][cell] == clock, name)
        reset = 'emit_rst' if clock == TX else 'read_rst'
        require(mapped['sync_controls'][cell] == [reset, True], name)
    require({c['key'] for c in report['chains']} == chains.keys(), 'synchronizer identity')
    for chain in report['chains']:
        require(chains[chain['key']] == [regs[c] for c in chain['cells']], chain)
        require(chain['waived'] == waive, chain)
    if swapped:
        # This is the known fault, not a relaxation of the reference inventory.
        swap = {'offer_a': 'offer_b', 'offer_b': 'offer_a'}
        bad = {(swap.get(pin, pin), sink) for pin, sink in pairs}
        require(len(bad ^ pairs) == 4, 'two unexpected and two lost paths')
        pairs = bad
    clocks.update({pin: clock for pin, (clock, _, _) in data.items()})
    timed = {}
    for chain, stages in chains.items():
        for i in (0, 1):
            timed[stages[i], stages[i+1]] = (chain, i+1)

    def origin(pin, suffix):
        if pin in data:
            return pin
        name, port = pin.split('/')
        require(port == suffix, pin)
        return regs[name]

    for corner in CORNERS:
        view = report['views'][corner]
        expected = {(a, b, mode) for a, b in pairs for mode in ('min', 'max')}
        require(view['missing'] == 0 and view['waived'] == (8 if waive else 0), corner)
        for point in view['points']:
            a, b = origin(point['start'], 'Q'), origin(point['end'], 'D')
            expected.remove((a, b, point['mode']))
            require((point['launch'], point['capture']) == (clocks[a], clocks[b]), point)
            require((point.get('chain'), point.get('stage')) == timed.get((a, b), (None, None)), point)
            if waive and clocks[a] != clocks[b]:
                require(point['status'] == 'waived' and point['stage'] == 1, point)
            else:
                # Common phase of 8 ns and 12 ns -> closest positive spacing 4 ns.
                period = 4 if clocks[a] != clocks[b] else {TX: 8, RX: 12}[clocks[b]]
                interval = 0 if point['mode'] == 'min' else period*1_000_000
                require(point['interval_fs'] == interval and point['status'] == 'MET', point)
        require(not expected, expected)
        for mode in ('min', 'max'):
            worst = view[mode]['worst']
            require(worst['slack_fs'] == min(p['slack_fs'] for p in view['points']
                    if p['mode'] == mode and p['status'] != 'waived'), worst)
            for pin in ('start', 'end'):
                signal = origin(worst[pin], 'Q' if pin == 'start' else 'D')
                name = f'two_lane.{signal}' if signal in data else signal
                require(worst[pin + '_sources'][0]['signal'] == name, worst)
        print(corner, view['observed'], view['waived'], view['min']['worst']['slack_ns'],
              view['max']['worst']['slack_ns'])


if __name__ == '__main__':
    root = Path(sys.argv[1])
    for name in ['common', 'independent', 'swapped']:
        print(name)
        check(json.loads((root / name / 'report.json').read_text()),
              name == 'independent', name == 'swapped')
