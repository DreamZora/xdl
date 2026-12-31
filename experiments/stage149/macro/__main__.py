"""Run the actual selector and target tools without mounting Python, user files or the repository."""
import argparse
import json
from pathlib import Path
from shutil import copy, copytree, which
from subprocess import run
from tempfile import TemporaryDirectory

from experiments.stage133.__main__ import sandbox

HERE = Path(__file__).resolve().parent
OLD = HERE.parents[1] / 'stage132/physical'


def check(exe, work):
    package = copytree(HERE.parents[1] / 'stage138macro/quicklogic', work / 'package')
    copy(OLD / 'dual_port.xum', work)
    rtl = Path(copy(OLD / 'macro/xc7_pair.v', work))
    profile = Path(copy(HERE / 'model.toml', work))
    for name in ('table.toml', 'requests.jsonl'):
        copy(HERE / name, work)
    share = Path(which('yosys')).resolve(strict=True).parents[1] / 'share/yosys'
    prefix = sandbox(exe, work)
    for name in ('quicklogic', 'abc9_map.v', 'abc9_model.v', 'abc9_unmap.v',
                 'simlib.v', 'cmp2lut.v', 'mul2dsp.v'):
        prefix.extend(['--ro-bind', share / name, f'/usr/share/yosys/{name}'])

    def invoke(*args, status=0, error=None):
        proc = run([*prefix, '/xumi', *args], capture_output=True, text=True, timeout=150)
        if proc.returncode != status:
            raise AssertionError((args, proc.returncode, proc.stderr[-500:], proc.stdout[-1500:]))
        if error:
            if error not in proc.stderr or proc.stdout:
                raise AssertionError(proc)
            return
        if proc.stderr:
            raise AssertionError(proc.stderr)
        return json.loads(proc.stdout)

    invoke('extensions', '--extension', 'package', '--write-lock', 'model.lock')
    selection = ['memory', 'select', 'table.toml', '--requests', 'requests.jsonl',
                 '--macro', 'model.toml', '--select', 'macro', '--out', 'chosen']
    chosen = work / 'chosen'
    invoke(*selection, status=1, error='E_TRUST')
    selection.append('--trust')

    def candidate(summary):
        item, = (row for row in summary['candidates'] if row['strategy'] == 'macro')
        return item

    def reject(message):
        summary = invoke(*selection, status=2)
        item = candidate(summary)
        if summary['status'] != 'rejected' or item['compatible'] or chosen.exists() or message not in item['reason']:
            raise AssertionError((message, item))
        print('Rejected:', message, flush=True)

    config = profile.read_text()
    for key, replacement in [('width = 16', 'width = 8'), ('depth = 256', 'depth = 128'),
                             ('mask_grain = 8', 'mask_grain = 4')]:
        profile.write_text(config.replace(key, replacement))
        reject('macro requires')
    profile.write_text(config.replace('cell = "TDP36K"', 'cell = "missing_cell"'))
    reject('expected one mapped')
    profile.write_text(config.replace('brams_sim.v', 'missing_model.v'))
    reject('missing_model.v')
    mapping = package / 'map.ys'
    script = mapping.read_text()
    profile.write_text(config)
    mapping.write_text(script + '\n')
    reject('E_LOCK')
    mapping.write_text(script)
    # This model still simulates in Icarus. It must be rejected by model elaboration.
    model = (share / 'quicklogic/qlf_k6n10f/brams_sim.v').read_text()
    (work / 'box.v').write_text(model.replace('module TDP36K (', '(* blackbox *) module TDP36K ('))
    profile.write_text(config.replace('/usr/share/yosys/quicklogic/qlf_k6n10f/brams_sim.v', 'box.v'))
    reject('blackbox')
    profile.write_text(config)
    # An address/data-specific grant error outside the target package's standard trace.
    source = rtl.read_text()
    rtl.write_text(source.replace(" & {2{!collision}};", " & {2{!collision}} ^ (data == 32'hfe011234);"))
    reject('macro event 3')
    rtl.write_text(source)
    summary = invoke(*selection)
    item = candidate(summary)
    if not item['compatible'] or summary['selected'] != 'macro' or summary['status'] != 'selected':
        raise AssertionError(summary)
    for key, value in dict(batches=9, retries=2, cycles=11, accepted=8, dual_grants=3, reads=11).items():
        if item[key] != value:
            raise AssertionError((key, item))
    macro = item['macro']
    if (macro['top'] != 'mapped_pair' or macro['events'] != 22 or macro['checked'] != 21
            or macro['inventory']['TDP36K'] != 1 or '882 macro writes' not in macro['physical']):
        raise AssertionError(macro)
    if item != json.loads((chosen / 'selection.lock').read_text())['candidate']:
        raise AssertionError('missing qualification evidence')
    artifact = chosen / 'mapped.v'
    mapped = artifact.read_bytes()
    if b'TDP36K' not in mapped:
        raise AssertionError('selected macro is absent from delivered Verilog')
    artifact.write_bytes(mapped + b'\n')
    invoke(*selection, '--check', status=1, error='mapped.v')
    artifact.write_bytes(mapped)
    again = invoke(*selection, '--check')
    if again['status'] != 'checked' or candidate(again) != item:
        raise AssertionError('rebuild changed the qualification')
    print('Recovered:', macro['inventory'], macro['checked'], 'observations, rebuilt and locked')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('compiler', type=Path)
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        check(args.compiler, Path(tmp))
