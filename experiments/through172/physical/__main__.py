"""Rebuild HX8K fixtures, retaining the netlists, timing and decoded waveforms per seed."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path

from experiments.stage33b.__main__ import run
from experiments.stage78lang import require
from experiments.stage94.hx8k import MHZ, SEEDS
from . import chain, fabric, ip, packet, station
from .device import device
from .faults import arc_fault, pin_faults


CASES = {key: module.build for module in (fabric, packet, chain, ip, station) for key in module.names}


def check_pairs(out, runs):
    pairs = [('hand', 'two'), ('remote', 'reply_generated'),
             ('fixed_history', 'param_history'), ('fixed_blink', 'param_blink')]
    pairs.extend((key, key.replace('_hand', '_generated')) for key in chain.names if key.endswith('_hand'))
    pairs.extend((key, key.replace('_plain', '_group')) for key in packet.names if key.endswith('_plain'))
    pairs.extend((cfg+'_fixed', cfg+'_'+mode) for cfg in station.colors for mode in ('extended', 'param'))
    for left, right in pairs:
        if left in runs and right in runs:
            for artifact in ('board.pcf', 'drive.txt'):
                require((out/left/artifact).read_bytes() == (out/right/artifact).read_bytes(),
                        (left, right, artifact))
    if {'param_history', 'param_wide'} <= runs.keys():
        require((out/'param_history/dut.sv').read_bytes() == (out/'param_wide/dut.sv').read_bytes(),
                'history was re-specialized')
    if {'red_param', 'blue_param'} <= runs.keys():
        a, b = (out/(cfg+'_param')/'parametric/design.sv' for cfg in station.colors)
        require(a.read_bytes() == b.read_bytes(), 'digest was re-specialized')
    sockets = {(out/key/'board.pcf').read_bytes() for key in station.names if key in runs}
    require(len(sockets) <= 1, 'station pins changed')


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('compiler', type=Path)
    cli.add_argument('out', type=Path)
    cli.add_argument('--only', choices=CASES, nargs='+')
    cli.add_argument('--jobs', type=int, default=2)
    args = cli.parse_args()
    exe, out = args.compiler.resolve(strict=True), args.out.resolve()
    chosen = args.only or CASES
    require(len(chosen) == len(set(chosen)), 'duplicate case')
    out.mkdir(parents=True)
    version = run(out, exe, '--version').strip()

    def build(key):
        work = out/key
        work.mkdir()
        design = CASES[key](work, exe, key)
        data = device(work, design)
        if key == 'frame_group':
            data['faults'] = pin_faults(work/'1', design)
        if key == 'remote':
            data['faults'] = dict(missing_enable=arc_fault(work/'1'))
        (work/'result.json').write_text(json.dumps(data, indent=2) + '\n')
        print(key, data['mapped_samples'], 'observations,', len(data['routes']), 'replays', flush=True)
        return key, data

    # Start the long multi-clock bus traces first.
    queue = sorted(chosen, key=lambda k: not (k == 'remote' or k.startswith('reply_')))
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        runs = dict(pool.map(build, queue))
    check_pairs(out, runs)
    report = dict(version=version, device='HX8K-CT256', target_mhz=MHZ, seeds=SEEDS, runs=runs)
    (out/'report.json').write_text(json.dumps(report, indent=2, sort_keys=True) + '\n')
    for key, data in runs.items():
        for seed, row in data['routes'].items():
            require(not row['no_registered_path'], (key, seed, 'no setup path', row['no_registered_path']))
            for name, clock in row['setup'].items():
                require(clock['slack_ns'] >= 0, (key, seed, name, clock))


if __name__ == '__main__':
    main()
