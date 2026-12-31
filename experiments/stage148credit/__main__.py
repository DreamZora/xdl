"""Replay every transaction in both applications and all four hardware views."""
import argparse
import json
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory

from experiments.iteration.standalone import RUNTIME, isolated_run
from experiments.stage78lang import require
from experiments.stage96.runner import session
from experiments.stage107.__main__ import expected, write_rows
from experiments.stage140math.__main__ import hardware
from . import audio, readback

HERE = Path(__file__).resolve().parent
FORMATS = ['sv', 'v', 'rtlil', 'gates']


def samples(case):
    def values(bits):
        return {name: int(value, 2) for name, value in bits.items()}

    for i in range(0, len(case.rows), 2):
        pins, before = case.rows[i]
        clk, after = case.rows[i+1]
        require(not pins['clk'] and clk == dict(pins, clk=1), (case.name, i))
        row = dict(inputs={k: v for k, v in pins.items() if k != 'clk'}, expect=values(after))
        if i:
            row['before'] = values(before)
        yield row


def bindings(work, item, key):
    text = item.source
    if key == 'std':
        text = text.replace('import trial.credit', 'import std.stream as credit')
    path = work / (item.top + '.xum')
    path.write_text(text)
    return path


def check_layout(art, item, key):
    defs = art['ir']['definitions']
    instance, = defs[item.top]['instances'].values()
    unit = defs[instance['definition']]
    require(unit['module'] == key + '$$reorder', unit['module'])
    payload = unit['type_parameters']['T']
    w, d = item.params['W'], item.params['D']
    data = unit['signals']['cells']['layout']
    if item.top == 'readback':
        require(payload['name'] == 'Reply' and data['element_layout'] == payload, payload)
        require([(f['name'], f['low']) for f in payload['fields']] == [('failed', w), ('data', 0)],
                payload)
        w += 1
    else:
        require(data['element'] == payload['type'] == f'sint[{w}]', data)
    require(data['shape'] == [d] and data['width'] == d * w, data)
    total = sum(s['width'] for s in unit['signals'].values() if s['role'] == 'register')
    want = d * (w + 2) + 2 * (item.outputs['tag'] + d.bit_length())
    require(total == want, (total, want))
    return total


def faults(work, exe, req, good, path, item, rows):
    text = path.read_text()
    trials = {'missing_root': (dict(library_roots=[]), 'E_IMPORT'),
              'zero_depth': (dict(params=dict(D=0)), 'E_PARAM')}

    def change(body):
        require(body != text, 'fault not injected')
        return dict(overlays={str(path): body})

    if item.top == 'readback':
        field = 'struct Reply { failed: bit, data: uint[W] }'
        other = text.replace(field, field + '\n    ' + field.replace('Reply', 'Other'))
        trials['same_width'] = (change(other.replace('T = Reply', 'T = Other')), 'E_TYPE')
        broken = text.replace('failed = fault', 'failed = 0')
        witness = (9, 'after', 'error', 1, 0)
    else:
        broken = text.replace('book.dst.valid & take', 'book.dst.valid')
        witness = (8, 'after', 'filtered', 0, 192)
    trials['behavior'] = (change(broken), 'E_MISMATCH')
    result = {}
    for kind, (override, code) in trials.items():
        bad = dict(req, **override)
        _, failed, fixed = session(work, exe, [req, bad, req])
        cold, = session(work, exe, [bad])
        diag = failed['diagnostic']
        require(not failed['ok'] and 'artifacts' not in failed and diag == cold['diagnostic']
                and diag['code'] == code, (kind, diag))
        require(fixed['ok'] and fixed['artifacts'] == good['artifacts']
                and fixed['trace'] == good['trace'], kind)
        if code == 'E_MISMATCH':
            event = diag['event']
            got = tuple(event[k] for k in ('index', 'phase', 'signal', 'expected', 'actual'))
            require(got == witness and failed['trace'] == good['trace'][:got[0]-1], diag)
            built, = session(work, exe, [{k: v for k, v in bad.items() if k != 'sim'}])
            hardware(work, item.top, built['artifacts'], item.inputs, item.outputs, rows, fault=witness)
            result[kind] = witness
        else:
            result[kind] = code
    return result


def verify(work, exe, item, key, explicit=False):
    path = bindings(work, item, key)
    rows = list(samples(item))
    params = item.params
    libs = []
    if explicit:
        path.write_text((HERE/'explicit'/path.name).read_text())
        params = dict(W=params['W'])
        if item.top == 'audio':
            (work/'readback.xum').write_text((HERE/'explicit/readback.xum').read_text())
            libs.append('readback.xum')
    write_rows(work, rows, 'samples')
    req = dict(version=1, top=path.name, params=params, libs=libs, sim='samples',
               library_roots=[] if explicit else ['lib'], emit=FORMATS + ['ir'])
    good, warm = session(work, exe, [req, req])
    require(good['ok'], good.get('diagnostic'))
    art = good['artifacts']
    require(good['trace'] == warm['trace'] == expected(rows) and art == warm['artifacts']
            and warm['plan_reused'], (item.name, 'warm replay'))
    report = dict(cycles=len(rows), transactions=item.counts)
    if not explicit:
        report['window_bits'] = check_layout(art, item, key + ('$stream' if key == 'std' else '$credit'))
        if params == dict(D=3, W=8):
            report['faults'] = faults(work, exe, req, good, path, item, rows)
    report['cost'] = hardware(work, item.top, art, item.inputs, item.outputs, rows)
    return report


def isolate(work, exe, item, key, static):
    path = bindings(work, item, key)
    rows = list(samples(item))
    write_rows(work, rows, 'samples')
    run = isolated_run(work, exe, runtime=() if static else RUNTIME)
    cmd = [path.name, '--library-root', 'lib', '-P', f"W={item.params['W']}",
           '-P', f"D={item.params['D']}"]
    run(path.name, '--emit', 'sv', error='E_IMPORT')
    run(path.name, '--library-root', 'lib', '-P', 'D=0', error='E_PARAM')
    for fmt in FORMATS:
        require(b'reorder' in run(*cmd, '--emit', fmt), (item.name, fmt))
    want = expected(rows)
    for engine in ('interpreter', 'orc') if static else ('interpreter',):
        want[-1]['engine'] = engine
        trace = run(*cmd, '--engine', engine, '--sim', 'samples')
        require(list(map(json.loads, trace.splitlines())) == want, (item.name, engine))
    return want[-1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('compiler', type=Path)
    parser.add_argument('--library-root', type=Path, default=HERE/'lib')
    parser.add_argument('--isolated', action='store_true', help='base-runtime interpreter only')
    parser.add_argument('--static-orc', action='store_true', help='both engines without system libraries')
    args = parser.parse_args()
    lib = args.library_root.resolve(strict=True)
    key = 'std' if (lib/'std/stream.xum').is_file() else 'trial'
    exe = args.compiler.resolve(strict=True)
    report = {}
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        copytree(lib/key, work/'lib'/key)
        first = readback.case(8, 3)
        require(list(samples(first))[:12] == list(map(json.loads, (HERE/'short.jsonl').read_text().splitlines())),
                'stale short example')
        if not (args.isolated or args.static_orc):
            report['explicit_readback'] = verify(work, exe, first, key, explicit=True)
            report['explicit_audio'] = verify(work, exe, audio.case(8, 3), key, explicit=True)
        cases = [first, readback.case(1, 1), readback.case(5, 4),
                 audio.case(8, 3), audio.case(1, 1), audio.case(17, 4)]
        if args.isolated or args.static_orc:
            cases.extend([readback.case(129, 2), audio.case(129, 3)])
        for item in cases:
            if args.isolated or args.static_orc:
                report[item.name] = isolate(work, exe, item, key, args.static_orc)
            else:
                report[item.name] = verify(work, exe, item, key)
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
