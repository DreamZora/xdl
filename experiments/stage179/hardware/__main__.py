"""Compare the two typed paths to independent pin oracles on four outputs and HX8K."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import re
from shutil import copyfile
from types import SimpleNamespace

from experiments.evidence_output import save_report
from experiments.stage5.__main__ import version
from experiments.stage33b.__main__ import run
from experiments.stage78lang import require, word
from experiments.stage94.hx8k import MHZ, SEEDS
from experiments.stage132.score.hardware import hardware
from experiments.through172.physical.device import device, simulate
from ..frame.__main__ import hardware_case as frame
from ..writeback.__main__ import hardware_case as writeback


PROJECTS = {'frame': frame, 'writeback': writeback}
SOCKET_FILES = ('board.pcf', 'decode.pcf', 'drive.txt')


def stimuli(design):
    """The generic and physical benches differ in clock drive order, not sampled data."""
    require(len(design.rows) > 1 and design.events, 'expected an explicit event calendar')
    rows = []
    previous = None
    for index, (inputs, expected, before) in enumerate(design.rows):
        require(before is None and inputs.keys() == design.ports.keys(), (index, inputs, before))
        require(all(0 <= inputs[k] < 1 << w for k, w in design.ports.items()), inputs)
        if any(inputs[c] for c in design.clocks):
            require(previous is not None and all(not previous[c] for c in design.clocks)
                    and all(previous[k] == inputs[k] for k in design.inputs),
                    (index, 'need a settled low phase before each pulse'))
        previous = inputs
        if expected is None:
            require(index == 0, (index, 'missing expected output'))
            rows.append((inputs, {}))
            continue
        require(expected.keys() == design.outputs.keys(), (index, expected))
        require(all(0 <= expected[k] < 1 << w for k, w in design.outputs.items()), expected)
        rows.append((inputs, {k: word(expected[k], w) for k, w in design.outputs.items()}))
    return SimpleNamespace(name=design.top, top=design.top, inputs=design.ports,
                           outputs=design.outputs, rows=rows)


def swapped_receiver(work, design, checked):
    """Decode the same .asc with two received grant bits reversed, then restore it."""
    original = (work/'decode.pcf').read_text()
    swapped, count = re.subn(r'^set_io grant\[([01])\] ', lambda m: f'set_io grant[{1-int(m[1])}] ',
                             original, flags=re.M)
    require(count == 2 and design.outputs['grant'] == 2, 'need two grant pins')
    (work/'swapped.pcf').write_text(swapped)
    step, value = next((i, output['grant']) for i, (_, output, _) in enumerate(design.rows, 1)
                       if output and output['grant'] in (1, 2))
    wanted = f'swapped step={step} event.grant: expected={value:02b} got={3-value:02b}'

    def decode(label, pcf):
        rtl = run(work, 'icebox_vlog', '-d', 'ct256', '-c', '-p', pcf, '-n', 'Chip', 'unpacked.asc')
        (work/(label+'.v')).write_text(rtl)
        if label == 'restored':
            require(rtl == (work/'decoded.v').read_text(), 'restored receiver changed')
        return simulate(work, design, label, {})

    try:
        decode('swapped', 'swapped.pcf')
    except ValueError as failure:
        require(str(failure) == wanted, (str(failure), wanted))
    else:
        raise ValueError('swapped grant pins escaped')
    restored = decode('restored', 'decode.pcf')
    require(restored == checked, 'incomplete recovery')
    return dict(first_difference=wanted, restored_samples=restored)


def evaluate(work, design, cmd, fault):
    case = stimuli(design)
    port_order = {}

    def inspect(work, case, fmt, top):
        # Named connections would mask an edit to a positional user's interface.
        port_order[fmt] = list(top['ports'])

    costs = hardware(work, cmd, case, None, {}, inspect=inspect)
    require(costs.keys() == {'sv', 'v', 'rtlil', 'gates'}, costs)
    socket = work/'hx8k'
    socket.mkdir()
    copyfile(work/'dut.sv', socket/'dut.sv')
    physical = device(socket, design)
    checked = sum(post is not None for _, post, _ in design.rows)
    require(physical['mapped_samples'] == checked and not physical['socket']['loader_bits'],
            (work, 'incomplete direct-pin check'))
    for seed, route in physical['routes'].items():
        require(route['placed_samples'] == route['decoded_samples'] == checked, (work, seed))
        # The endpoint audit covers LC state. A new hard-block mapping needs its own audit.
        require(route['cells'].keys() <= {'ICESTORM_LC', 'SB_IO', 'SB_GB'}, route['cells'])
        require(route['setup'].keys() == route['ff_by_clock'].keys() == set(design.clocks)
                and all(clock['slack_ns'] >= 0 for clock in route['setup'].values()),
                (work, seed, route['setup'], route['ff_by_clock']))
    result = dict(generic=costs, port_order=port_order, **physical)
    if fault:
        result['receiver'] = swapped_receiver(socket/'1', design, checked)
    save_report(work/'result.json', json.dumps(result, indent=2, sort_keys=True) + '\n')
    print(work.name, checked, 'pin observations per replay,', len(SEEDS), 'routes', flush=True)
    return result


def delta(hand, generated):
    def difference(a, b):
        return {k: b.get(k, 0) - a.get(k, 0) for k in a.keys() | b.keys()}

    generic = {fmt: difference(row, generated['generic'][fmt])
               for fmt, row in hand['generic'].items()}
    routes = {}
    for seed, a in hand['routes'].items():
        b = generated['routes'][seed]
        ns = {clock: round(b['setup'][clock]['ns'] - row['ns'], 3)
              for clock, row in a['setup'].items()}
        routes[seed] = dict(cells=difference(a['cells'], b['cells']), path_ns=ns,
                            ff_by_clock=difference(a['ff_by_clock'], b['ff_by_clock']))
    return dict(generic=generic, mapped=difference(hand['mapped'], generated['mapped']), routes=routes)


def compare(out, exe, project, extended):
    key = project + ('_extended' if extended else '_base')
    left, right = out/(key+'_hand'), out/(key+'_generated')
    left.mkdir()
    right.mkdir()
    build = PROJECTS[project]
    hand, reference = build(left, exe, extended, False)
    generated, design = build(right, exe, extended, True)
    require(reference == design, (key, 'different loads, stimuli or expected pins'))
    if project == 'frame':
        require(len(design.clocks) == 1 and design.synchronizers == 0, key)
        require(design.outputs['word'] == (16 if extended else 14), key)
    else:
        require(len(design.clocks) == 2 and design.synchronizers == 2, key)
        high = any(post and post['valid'] and post['tag_out'] & 16 for _, post, _ in design.rows)
        require(high == extended, (key, 'tag high bit'))
    a = evaluate(left, reference, hand, False)
    b = evaluate(right, design, generated, project == 'frame')
    require(a['port_order'] == b['port_order'], (key, 'positional interface changed'))
    for filename in SOCKET_FILES:
        require((left/'hx8k'/filename).read_bytes() == (right/'hx8k'/filename).read_bytes(),
                (key, filename))
    return key, dict(hand=a, generated=b, generated_minus_hand=delta(a, b))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('compiler', type=Path)
    parser.add_argument('out', type=Path)
    parser.add_argument('--jobs', type=int, default=2)
    args = parser.parse_args()
    exe, out = args.compiler.resolve(strict=True), args.out.resolve()
    out.mkdir(parents=True)
    require(SEEDS == (1, 7, 41) and MHZ == 50, 'frozen placement settings changed')
    tools = dict(xumi=version(exe, '--version'), yosys=version('yosys', '-V'),
                 iverilog=version('iverilog', '-V'), nextpnr=version('nextpnr-ice40', '--version'))
    revision = version('git', 'rev-parse', 'HEAD')
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        tasks = [pool.submit(compare, out, exe, project, extended)
                 for project in PROJECTS for extended in (False, True)]
        pairs = dict(task.result() for task in tasks)
    # Changing the internal ticket type must not disturb the writeback socket.
    for name in SOCKET_FILES:
        require((out/'writeback_base_hand'/'hx8k'/name).read_bytes()
                == (out/'writeback_extended_hand'/'hx8k'/name).read_bytes(), name)
    not_run = ['hold', 'external_io', 'recovery_removal', 'cdc_reliability', 'board_programming',
               'power_on', 'electrical']
    report = dict(source=revision, tools=tools, device='HX8K-CT256', target_mhz=MHZ,
                  seeds=SEEDS, pairs=pairs, not_run=not_run)
    save_report(out/'report.json', json.dumps(report, indent=2, sort_keys=True) + '\n')


if __name__ == '__main__':
    main()
