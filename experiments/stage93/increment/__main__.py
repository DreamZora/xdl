"""Run independent acceptance first, then measure both edit paths on Linux."""
import argparse
from pathlib import Path
import json
import platform

from ...stage7d.interactive import percentiles
from . import public
from .replay import ALL, experiment


def summary(report):
    for mode in ['edit', 'delivery']:
        for name, row in report[mode].items():
            def stats(side):
                p50, p95 = percentiles([ns / 1e6 for ns, _, _ in row[side]])
                return f"{p50:.2f}/{p95:.2f} ({max(peak for _, _, peak in row[side])} KiB)"
            print(mode, name, row['outcome'], stats('cold'), stats('warm'))


def run(name, compiler, short):
    if name == 'hold':
        from .hold.case import snapshots
    else:
        snapshots = getattr(public, name)
    cases = list(snapshots())
    delivery = experiment(compiler, cases, ALL, 1 if short else 7)
    edit = experiment(compiler, cases, [], 1 if short else 101, delivery)
    return dict(workload=name, python=platform.python_version(), platform=platform.platform(),
                order='cold first on even (round + index), starting at zero',
                units=['ns', 'rss_kib', 'high_water_kib'], delivery=delivery, edit=edit)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--compiler', type=Path, default=Path('target/release/xumi'))
    parser.add_argument('--quick', action='store_true')
    parser.add_argument('--output', type=Path)
    parser.add_argument('workloads', nargs='+', choices=['irq', 'conv', 'hold'])
    args = parser.parse_args()
    for name in args.workloads:
        data = run(name, args.compiler.resolve(strict=True), args.quick)
        print(name)
        summary(data)
        if args.output:
            args.output.mkdir(parents=True, exist_ok=True)
            (args.output / f'{name}.json').write_text(json.dumps(data, indent=2) + '\n')


if __name__ == '__main__':
    main()
