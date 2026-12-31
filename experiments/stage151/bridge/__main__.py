"""Test one generated register window at two addresses with isolated native xumi."""
import argparse
import json
from pathlib import Path
import re
from shutil import copyfile, copytree
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from experiments.mcu.bridge import check_apb
from experiments.stage6a.oracle import vectors_text
from experiments.stage78lang.replay import require
from experiments.stage97.protocols.apb.__main__ import hardware
from experiments.stage97.protocols.monitor import check_ahb, trace
from experiments.stage141events.__main__ import sandbox

from .oracle import INPUTS, OUTPUTS, vectors


HERE = Path(__file__).resolve().parent
PANEL = HERE.parents[1] / 'stage123'
APB = HERE.parents[1] / 'stage97/protocols/apb'
ARGS = ['window.xum', '--lib', 'panel.xum', '--lib', 'apb_panel.xum',
        '--library-root', 'adapter', '--library-root', 'apb', '--library-root', 'lib']


def invoke(cmd, status=0, error=None):
    proc = subprocess.run(cmd, text=True, capture_output=True, timeout=60)
    require(proc.returncode == status, (cmd, proc.returncode, proc.stderr[:400], proc.stdout[-400:]))
    if error:
        require(error in proc.stderr, proc.stderr[:400])
    else:
        require(not proc.stderr, proc.stderr[:400])
    return proc


def prepare(work, exe, gain):
    table = (PANEL/'panel.toml').read_text().replace('offset = 0x00', f'offset = {gain}')
    source = work/'panel.toml'
    source.write_text(table.replace('0x04', '0x08'))
    out = work/'generated'
    out.mkdir()
    # Mount only the new output directory writable, not the copied project.
    box = sandbox(exe, work)
    cmd = [*box[:-1], '--bind', str(out), '/output', '/xumi', 'regmap', 'panel.toml',
           '--out', '/output/bank']
    failed = invoke(cmd, 1, 'E_REGMAP: panel.toml: register[2].offset: 0x8 overlaps register[1]')
    require(not failed.stdout and not any(out.iterdir()), 'publication after address conflict')
    source.write_text(table)
    invoke(cmd)
    out = out/'bank'
    for file in ('panel.h', 'panel.rs'):
        definition = next(s for s in (out/file).read_text().splitlines() if 'GAIN_OFFSET' in s)
        require(f'0x{gain:08x}' in definition, definition)
    copyfile(out/'panel.xum', work/'panel.xum')
    copyfile(PANEL/'bus/apb_panel.xum', work/'apb_panel.xum')
    copyfile(HERE/'window.xum', work/'window.xum')
    copytree(PANEL/'bus/lib', work/'adapter')
    copytree(APB/'lib', work/'apb')
    copytree(HERE/'lib', work/'lib')
    failure = invoke([*box, *ARGS[:-2], '--emit', 'sv'], 1, 'E_IMPORT: unbound library io.ahb_apb')
    require(not failure.stdout, 'SV produced despite missing bridge')


def observe(box, engine, rows, gain):
    cmd = [*box, *ARGS, '--engine', engine]
    lines = invoke([*cmd, '--sim', 'vectors.jsonl']).stdout.splitlines()
    require(json.loads(lines[-1]) == dict(engine=engine, samples=len(rows),
                                           checked=len(rows), status='ok'), lines[-1])
    frame = SimpleNamespace(vectors=rows)
    actual = trace(vectors_text(frame).splitlines(), lines)
    for i, ((_, got, old), (_, want, prior)) in enumerate(zip(actual, rows, strict=True)):
        require(got == want and (old == prior if i else old is None), (i + 1, got, want))
    ahb = check_ahb(actual)
    apb = check_apb(actual)
    # Count side effects only at a successful transfer; waiting with PSEL
    # still high does not by itself cause any peripheral access.
    done = [before for pins, _, before in actual if not pins['rst'] and before['pready']
            and not before['pslverr']]
    overlap = sum(p['htrans'] == 2 and b['hready'] and (b['penable'] or b['hresp'])
                  for p, _, b in actual if not p['rst'])
    reads = sum(not b['pwrite'] and b['paddr'] == 12 for b in done)
    masks = sorted({b['pstrb'] for b in done if b['paddr'] == gain and b['pwrite']})
    require(ahb['cancelled'] == apb['cancelled'] == 2 and ahb['errors'] == apb['errors'] + 6,
            (ahb, apb))
    require(masks == [1, 2, 3, 4, 8, 12, 15] and overlap and reads == 26, (masks, overlap, reads))

    monitor = json.loads(invoke([*cmd, '--verify', '--sim', 'pins.jsonl']).stdout)
    require(monitor['engine'] == engine and monitor['status'] == 'bounded_pass', monitor['first'])
    rules = {rule['name']: rule for rule in monitor['rules']}
    require(len(rules) == 10 and all(r['status'] in ('bounded_pass', 'covered') and r['hits']
                                     for r in rules.values()), rules)
    require(rules['waiting']['hits'] == apb['stalls'] and
            rules['propagated']['hits'] == apb['errors'] and rules['denied']['hits'] == 6, rules)
    return dict(ahb=ahb, apb=apb, overlap=overlap, read_clear=reads, masks=masks)


def mutations(work, box, engine, rows, expected):
    source = work/'lib/io/bridge.xum'
    original = source.read_text()
    results = {}
    cmd = [*box, *ARGS, '--engine', engine]
    pins = work/'pins.jsonl'
    stimulus = pins.read_text()
    records = stimulus.splitlines()
    stalled = json.loads(records[4])
    stalled['inputs']['hwdata'] ^= 1
    records[4] = json.dumps(stalled)
    pins.write_text('\n'.join(records) + '\n')
    illegal = json.loads(invoke([*cmd, '--verify', '--sim', 'pins.jsonl'], 1).stdout)
    require(illegal['first']['row'] == 5 and illegal['first']['name'] == 'command', illegal['first'])
    results['unstable_data'] = dict(row=5, rule='command')
    pins.write_text(stimulus)
    require(observe(box, engine, rows, 0) == expected, 'restored data')
    for name, old, new, first in [
        ('next_address', 'selected ? address', 'selected ? haddr', (7, 'before', 'paddr', 0, 12)),
        ('aliased_high', '4294967292', '65532', (61, 'after', 'paddr', 0x80000000, 0)),
        ('widen_write', 'half_mask : byte_mask', 'half_mask : 15', (19, 'after', 'pstrb', 1, 15)),
        ('repeat_write', 'let take = ready', 'let take = !(success & writing) & ready',
         (6, 'after', 'hready', 0, 1)),
        ('skip_tail', 'let last_error = phase == Phase.finish_error',
         'let last_error = (phase == Phase.finish_error) | first_error', (38, 'after', 'hready', 0, 1)),
    ]:
        require(original.count(old) == 1, name)
        changed = original.replace(old, new)
        if name == 'repeat_write':
            changed = changed.replace('ready ? Phase.idle', 'success & writing ? Phase.access : ready ? Phase.idle')
        source.write_text(changed)
        failure = invoke([*cmd, '--sim', 'vectors.jsonl'], 1, 'E_MISMATCH')
        diff = re.search(r'sample (\d+) phase=\w+ signal=\w+ expected=\d+ actual=\d+', failure.stderr)
        witness = 'sample {} phase={} signal={} expected={} actual={}'.format(*first)
        require(diff and diff.group() == witness and len(failure.stdout.splitlines()) == first[0] - 1,
                (name, failure.stderr[:240]))
        results[name] = diff.group()
        if name in ('repeat_write', 'skip_tail'):
            monitor = json.loads(invoke([*cmd, '--verify', '--sim', 'pins.jsonl'], 1).stdout)
            rule = 'follow_setup' if name == 'repeat_write' else 'fault'
            fault = monitor['first']
            require(monitor['status'] == 'failed' and fault['row'] == first[0] + 1 and
                    fault['instance'] == 'window.check' and fault['name'] == rule, fault)
            results[name + '_monitor'] = dict(row=fault['row'], rule=rule)
        if name == 'repeat_write':
            # Continue without a pin oracle to expose the second real write.
            steps = list(map(json.loads, invoke([*cmd, '--sim', 'pins.jsonl']).stdout.splitlines()))
            gains = [step['after']['q_gain'] for step in steps[5:7]]
            require(gains == [0xfee, 1], gains)
            results['twice_written'] = gains
        source.write_text(original)
        require(observe(box, engine, rows, 0) == expected, name)
    return results


def run(exe, jit, gain, synthesize):
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        prepare(work, exe, gain)
        rows = list(vectors(gain))
        case = SimpleNamespace(vectors=rows)
        text = vectors_text(case)
        if not gain:
            require((HERE/'short.jsonl').read_text() == vectors_text(SimpleNamespace(vectors=rows[:20])),
                    'stale short trace')
        (work/'vectors.jsonl').write_text(text)
        (work/'pins.jsonl').write_text(vectors_text(case, checks=False))
        summary = dict(samples=len(rows))
        for engine, compiler in [('interpreter', exe), ('orc', jit)]:
            box = sandbox(compiler, work)
            summary[engine] = observe(box, engine, rows, gain)
            if not gain:
                summary[engine]['faults'] = mutations(work, box, engine, rows, summary[engine])
        require(summary['interpreter'] == summary['orc'], 'engine coverage or fault mismatch')
        if synthesize:
            summary['hardware'] = hardware(work, [exe, *ARGS], 'window', INPUTS, OUTPUTS, rows)
        return summary


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('compiler', type=Path)
    parser.add_argument('--jit', type=Path, required=True)
    parser.add_argument('--simulation-only', action='store_true')
    args = parser.parse_args()
    print(json.dumps({offset: run(args.compiler.resolve(strict=True), args.jit.resolve(strict=True),
                                  offset, not args.simulation_only)
                      for offset in [0, 16]}, indent=2))
