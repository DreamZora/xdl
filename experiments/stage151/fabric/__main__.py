"""Regenerate and replay concurrent AXI4-Lite traffic with read-side effects."""
import argparse
from collections import Counter
import json
from pathlib import Path
import re
from shutil import copytree, copyfile
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from experiments.axi_lite.protocol import check, structural_ports
from experiments.iteration.standalone import RUNTIME, isolated_run
from experiments.stage6a.oracle import vectors_text, verify_trace
from experiments.stage78lang.replay import call, require
from experiments.stage92.mask.clients import edit
from experiments.stage97.protocols.apb.__main__ import hardware
from experiments.stage97.protocols.monitor import trace
from .oracle import INPUTS, OUTPUTS, pins, suite


HERE = Path(__file__).resolve().parent
PANEL = HERE.parents[1] / 'stage123/panel.toml'
INGRESS = HERE.parents[1] / 'stage97/protocols/axi_lite/lib'


def audit(rows):
    counts = Counter()
    for i in range(2):
        prefix = f'm{i}_'
        result = check([(pins(p, prefix) | {'rst': p['rst']}, pins(a, prefix), pins(b or {}, prefix))
                        for p, a, b in rows])
        require(all(result['handshake_order'].values()), result)
        counts.update(result['handshake_order'])
        for port in ('b', 'r'):
            require(result['stalls'][port] and
                    all(result['responses'][port][c] for c in ('00', '10', '11')), result)
            counts[port+'_replies'] += result['handshakes'][port]
            counts['slverr'] += result['responses'][port]['10']
            counts['decerr'] += result['responses'][port]['11']
        counts.update({k+'_cancelled': v for k, v in result['cancelled'].items()})
    for p, _, b in rows:
        if p['rst']:
            continue
        if b['s0_ack'] and b['s1_ack']:
            require(b['s0_owner'] != b['s1_owner'], b)
            counts['dual_commit'] += 1
        for i in range(2):
            bank = pins(b, f's{i}_')
            if bank['req'] and not bank['ack']:
                counts['wait'] += 1
            if not bank['ack'] or bank['err']:
                continue
            counts['write' if bank['wr'] else 'read'] += 1
            if not bank['wr'] and bank['addr'] % 32 == 12:
                counts['read_clear'] += 1
                if p[f's{i}_errors']:
                    counts['set_on_read_clear'] += 1
            peer = pins(b, f'm{1-bank["owner"]}_')
            if any(peer[ch+'valid'] and not p[f'm{1-bank["owner"]}_{ch}ready'] for ch in 'br'):
                counts['while_peer_stalled'] += 1
    require(all(counts[k] for k in ('dual_commit', 'wait', 'write', 'set_on_read_clear',
                                     'while_peer_stalled')), counts)
    return dict(counts)


def faults(work, cmd, case):
    # Inject failures only into the temporary copy. Keep the same expected trace.
    results = {}
    files = {'client': 'lib/io/client.xum', 'top': 'two_windows.xum'}
    changes = [
        ('alias', 'top', 'addr = mux0.addr & 31', 'addr = mux0.addr & 15',
         '48 phase=after signal=s0_err expected=0 actual=1'),
        ('route', 'top', 'data_a = bank0.rdata', 'data_a = bank1.rdata',
         '4 phase=after signal=m0_rdata expected=49 actual=50'),
        ('repeat_write', 'client', 'complete ? RESPONSE', '(complete & !writing) ? RESPONSE',
         '19 phase=after signal=m1_bvalid expected=1 actual=0'),
        ('early', 'top', 'ready = s0_ready', 'ready = 1',
         '7 phase=after signal=s0_ack expected=0 actual=1'),
        ('duplicate', 'client', '(writing ? bready : rready)', '(writing ? 0 : rready)',
         '24 phase=after signal=m0_bvalid expected=0 actual=1'),
    ]
    for name, file, old, new, expected in changes:
        source = work / files[file]
        original = source.read_text()
        require(old in original, old)
        source.write_text(original.replace(old, new, 1))
        run = subprocess.run([*cmd, '--sim', 'all.jsonl'], cwd=work, capture_output=True,
                             text=True, timeout=30)
        hit = re.search(r'E_MISMATCH: sample (\d+) phase=\w+ signal=\w+ expected=\d+ actual=\d+', run.stderr)
        require(run.returncode == 1 and hit and hit.group() == 'E_MISMATCH: sample ' + expected,
                (name, run.stderr))
        require(len(run.stdout.splitlines()) == int(hit[1])-1, name)
        results[name] = hit.group()
        if name == 'repeat_write':
            # A stuck issue repeats the target side effect, even if idempotent.
            plain = call(work, *cmd, '--sim', 'inputs.jsonl')
            repeated = trace((work/'inputs.jsonl').read_text().splitlines(), plain.splitlines())
            failures = [n for n, (_, a, _) in enumerate(repeated, 1)
                        if a['m0_violation'] or a['m1_violation']]
            require(failures and failures[0] == 22, ('ledger', failures[:2]))
            results['ledger'] = failures[0]
        source.write_text(original)
        verify_trace(case, call(work, *cmd, '--sim', 'all.jsonl'))
    return results


def exercise(work, compiler, jit, move, synth):
    copyfile(HERE/'two_windows.xum', work/'two_windows.xum')
    copytree(HERE/'lib', work/'lib')
    copytree(INGRESS, work/'ingress')
    text = PANEL.read_text()
    bases = [4096, 16384]
    if move:
        text = edit(text, 'offset = 0x00', 'offset = 0x10')
        bases.reverse()
    (work/'map.toml').write_text(text)
    call(work, compiler, 'regmap', 'map.toml', '--out', 'generated')
    cmd = ['two_windows.xum', '--lib', 'generated/panel.xum', '--library-root', 'lib',
           '--library-root', 'ingress']
    rows, stats = suite(bases, 16 if move else 0)
    require(stats['contended'] > 0, stats)
    case = SimpleNamespace(vectors=rows)
    vectors = vectors_text(case)
    (work/'all.jsonl').write_text(vectors)
    if not move:
        short = vectors_text(SimpleNamespace(vectors=rows[:5]))
        require(short == (HERE/'short.jsonl').read_text(), 'stale concurrent example')
    (work/'inputs.jsonl').write_text(vectors_text(case, checks=False))
    results = dict(samples=len(rows), **stats)
    missing = cmd[:-2]
    for args, needle in [(['-P', 'END_B=4128'], 'E_CONSTRAINT'),
                         (['-P', 'END_A=4129'], 'E_DIV')]:
        err = call(work, compiler, *cmd, *args, '--emit', 'sv', fails=True)
        require(needle in err, err)
    if move:
        cmd.extend(('-P', 'END_A=16416', '-P', 'END_B=4128'))
    streams = []
    for engine, tool in [('interpreter', compiler), ('orc', jit)]:
        if tool is None:
            continue
        run = isolated_run(work, tool, runtime=RUNTIME if engine == 'interpreter' else ())
        run(*missing, error='E_IMPORT')
        stream = run(*cmd, '--engine', engine, '--sim', 'all.jsonl').decode()
        _, end = stream.rstrip().rsplit('\n', 1)
        summary = json.loads(end)
        require(summary == dict(engine=engine, samples=len(rows), checked=len(rows), status='ok'), summary)
        actual = trace(vectors.splitlines(), stream.splitlines())
        for cycle, (found, expected) in enumerate(zip(actual, rows, strict=True), 1):
            require(found == expected, (engine, cycle, found, expected))
        streams.append(actual)
        results[engine] = audit(actual)
    require(all(other == streams[0] for other in streams), 'different native outputs')
    if move:
        results['injected'] = faults(work, [compiler, *cmd], case)
    if synth:
        results['hardware'] = hardware(work, [compiler, *cmd], 'two_windows', INPUTS, OUTPUTS, rows)
        net = json.loads((work/'generic.json').read_text())['modules']['two_windows']
        results['gate_paths'] = structural_ports(net, {'m0_': False, 'm1_': False})
    return results, streams[0]


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('compiler', type=Path)
    cli.add_argument('--jit', type=Path, help='fully static LLVM build')
    cli.add_argument('--simulation-only', action='store_true')
    args = cli.parse_args()
    for moved in (False, True):
        with TemporaryDirectory() as directory:
            result, _ = exercise(Path(directory), args.compiler.resolve(strict=True),
                                 args.jit.resolve(strict=True) if args.jit else None,
                                 moved, not args.simulation_only)
            print(json.dumps(dict(moved=moved, **result)), flush=True)
