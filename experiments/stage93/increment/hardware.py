"""Replay distinct multi-file snapshots and real route faults on all four exports."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from ...baselines.runner import interface, replay_hw
from ...stage7a.runner import invoke, success
from ...stage8a.tracking import DIRECT, FORMATS
from ...syntax.verify_rtl import run, write_dut
from .public import conv, irq


def harness(item, signature):
    """The signature sizes pins; only the independent case supplies values."""
    def ports(group):
        # The first failing output is selected by declaration order, not by
        # the alphabetical order of JSON object keys.
        fields = signature[group]
        order = sorted(fields, key=lambda name: (fields[name]['at']['line'],
                                                 fields[name]['at']['column']))
        return {name: fields[name]['width'] for name in order}

    domain, = signature['domains'].values()
    reset = domain['reset']
    if (signature['module'] != Path(item['top']).stem or signature['latch']
            or (domain['clock'], domain['edge']) != ('clk', 'rising')
            or (reset['signal'], reset['mode'], reset['active_high']) != ('rst', 'sync', True)):
        raise ValueError(f"{item['name']}: expected a synchronous, rising-edge design")
    inputs, outputs = ports('inputs'), ports('outputs')
    if inputs.pop('clk') != 1:
        raise ValueError('invalid clock width')
    spec = SimpleNamespace(INPUTS=inputs, OUTPUTS=outputs, SOURCES=[item['top']])
    rows = [(row['inputs'], row['expect'], row['before'] if i else dict.fromkeys(outputs, 0))
            for i, row in enumerate(item['rows'])]
    return interface(spec, rows)


def replay(work, binary, item):
    for name, source in item['files'].items():
        (work / name).write_text(source)
    command = [binary, item['top']]
    for name in sorted(item['files'].keys() - {item['top']}):
        command.extend(['--lib', name])
    for key, value in item['params'].items():
        command.extend(['-P', f'{key}={value}'])
    signature = json.loads(success(invoke(work, command, '--emit', 'signature')))
    case = harness(item, signature)
    result = dict(bytes={})
    fault = None
    if item.get('error') == 'E_MISMATCH':
        event = item['event']
        fault = tuple(event[k] for k in ('index', 'phase', 'signal', 'expected', 'actual'))
        result['first_mismatch'] = event
    else:
        result['samples'] = len(case.vectors)
    for target in FORMATS:
        source = success(invoke(work, command, '--emit', target))
        result['bytes'][target] = len(source.encode())
        dialect = target
        if target in DIRECT:
            (work / 'dut.il').write_text(source)
            run(work, 'yosys', '-q', '-p', f'read_rtlil dut.il; hierarchy -check -top {case.name}; '
                'check -assert; write_verilog -noattr converted.v')
            dialect, source = 'v', (work / 'converted.v').read_text()
        # Parse each DUT alone before attaching the shared SystemVerilog bench.
        write_dut(work, source, dialect)
        replay_hw(work, case, dialect, fault)
    return result


def exercise(binary, snapshots):
    seen, results = [], {}
    for item in snapshots():
        if item.get('error') == 'E_NAME':
            continue  # No hardware is emitted for a rejected source.
        if item.get('error') not in (None, 'E_MISMATCH'):
            raise ValueError(f"unclassified snapshot: {item['name']}")
        key = (item['top'], item['files'], item['params'], item['rows'], item.get('event'))
        if key in seen:
            continue
        seen.append(key)
        with TemporaryDirectory() as tmp:
            results[item['name']] = replay(Path(tmp), binary, item)
    if not any('first_mismatch' in row for row in results.values()):
        raise ValueError('no routing fault exercised')
    return results


def main():
    from .hold.case import snapshots

    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--compiler', type=Path, default=Path('target/release/xumi'))
    cli.add_argument('--json', type=Path)
    args = cli.parse_args()
    binary = args.compiler.resolve(strict=True)
    report = {}
    for name, make in [('irq', irq), ('conv', conv), ('hold', snapshots)]:
        report[name] = exercise(binary, make)
        print(f"{name}: {len(report[name])} distinct checks x {len(FORMATS)} exports")
    if args.json:
        args.json.write_text(json.dumps(report, indent=2) + '\n')


if __name__ == '__main__':
    main()
