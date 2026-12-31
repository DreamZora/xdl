"""Compare accepted cartons and each completed packet across the frozen arms."""
import argparse
import json
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory

from experiments.holdout import submitted
from experiments.iteration.standalone import isolated_run, RUNTIME
from experiments.stage78lang import require, word
from experiments.stage92.delay import Case
from experiments.stage141hold.__main__ import compare, encode, events, trace
from experiments.stage143memory.hardware import hardware
from .oracle import common_calendar, shipment, typed_ready, plain_ready

HERE = Path(__file__).resolve().parent
CONFIGS = ((3, 2), (2, 3), (5, 3))


def check_rows(run, cmd, rows, engine):
    got = run(*cmd, '--engine', engine, '--sim', '-', data=encode(rows).encode())
    compare(map(json.loads, got.splitlines()), trace(rows, 'sim', engine))


def exports(work, cmd, rows, i, o):
    inputs = dict(clk=1, rst=1, vi=1, di=i*8, keep=i, finish=1, ro=1)
    outputs = dict(ri=1, vo=1, items=o*8, present=o, end_box=1, amount=8)
    pins = []
    for row in events(rows):
        bits = {key: word(v, outputs[key]) if v is not None else 'x' * outputs[key]
                for key, v in row['expect'].items()}
        pins.append((row['inputs'], bits))
    case = Case('carton', 'carton', (work/'carton.xum').read_text(), inputs,
                outputs, dict(I=i, O=o), pins, {})
    return hardware(work, cmd, case)


def inject(work, exe, run, cmd, engines, rows, simulate_only):
    path = work/'carton.xum'
    original = path.read_text()
    fault = original.replace('drive present = ', 'drive present = tail ? 0 : ')
    require(original != fault, 'lost fault site')
    path.write_text(fault)
    first = next(k for k, row in enumerate(rows, 1) if row['expect']['end_box'])
    expected = rows[first-1]['expect']['present']
    require(expected == 1, 'first packet must be a short tail')
    (work/'rows.jsonl').write_text(encode(rows))
    # Compare failed CLI samples with the correct trace; also replay
    # the mutated pin timeline through all hardware paths.
    for engine in engines:
        req = dict(version=1, top='carton.xum', library_roots=['lib'], sim='rows.jsonl',
                   params=dict(I=3, O=2), engine=engine)
        out = json.loads(run('--session-v1', data=encode([req]).encode(), status=1))
        diag = out['diagnostic']
        event = diag['event']
        require(diag['code'] == 'E_MISMATCH' and event['signal'] == 'present' and
                event['index'] == first and event['phase'] == 'after' and
                event['expected'] == expected and event['actual'] == 0, diag)
        compare(out['trace'], trace(rows, 'sim', engine)[:first-1])
    if not simulate_only:
        broken = [{k: dict(v, present=0) if v.get('end_box') else v
                   for k, v in row.items()} for row in rows]
        exports(work, [exe, *cmd], broken, 3, 2)
    path.write_text(original)
    return dict(first=first, signal='present', expected=expected, actual=0)


def check(work, args, arm, summary, i, o):
    compiler = args.compiler.resolve(strict=True)
    typed = arm == 'typed'
    folder = submitted(HERE/'submissions')/arm/'1' if summary else HERE/('plain' if arm == 'equal' else arm)
    cmd = ['carton.xum', '-P', f'I={i}', '-P', f'O={o}']
    source = (folder/'carton.xum').read_text()
    if arm == 'equal':
        # A post-freeze control for the effect of buffer capacity alone.
        source = source.replace('C = I + O,', 'C = I + O - 1,').replace('left <= O', 'left < O')
    if typed:
        root = args.library_root or args.trial_root
        copytree(root, work/'lib')
        if args.library_root:
            source = source.replace('import trial.flows', 'import std.stream as flows')
        cmd.extend(['--library-root', 'lib'])
    (work/'carton.xum').write_text(source)
    run = isolated_run(work, compiler, runtime=() if args.static_orc else RUNTIME)
    engines = ('interpreter', 'orc') if args.static_orc else ('interpreter',)
    if typed:
        definitions = json.loads(run(*cmd, '--emit', 'ir'))['definitions']
        name = definitions['carton']['instances']['boxes']['definition']
        module = 'std$stream$$repack' if args.library_root else 'trial$flows$$repack'
        require(definitions[name]['module'] == module, name)
    ready = plain_ready if arm == 'plain' else typed_ready
    rows, counts = shipment(i, o, summary=summary, ready=ready)
    result = dict(arm=arm, summary=summary, i=i, o=o, cycles=len(rows), counts=counts)
    if (i, o) == (3, 2):
        if summary:
            public, _ = shipment(i, o, summary=True, ready=ready, public=True)
            for engine in engines:
                check_rows(run, cmd, public, engine)
        elif typed:
            result['fault'] = inject(work, compiler, run, cmd, engines, rows, args.simulation_only)
    for engine in engines:
        check_rows(run, cmd, rows, engine)
    if not args.simulation_only:
        result['costs'] = exports(work, [compiler, *cmd], rows, i, o)
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('compiler', type=Path)
    lib = parser.add_mutually_exclusive_group()
    lib.add_argument('--trial-root', type=Path, default=HERE.parent/'stage148flow/lib')
    lib.add_argument('--library-root', type=Path)
    parser.add_argument('--static-orc', action='store_true')
    parser.add_argument('--simulation-only', action='store_true')
    options = parser.parse_args()
    for i, o in CONFIGS:
        common_calendar(i, o)
        for summary in (False, True):
            arms = ('plain', 'typed') if summary else ('plain', 'typed', 'equal')
            for arm in arms:
                with TemporaryDirectory() as tmp:
                    result = check(Path(tmp), options, arm, summary, i, o)
                print(json.dumps(result, sort_keys=True), flush=True)
