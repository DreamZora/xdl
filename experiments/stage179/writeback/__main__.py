"""Compare a handwritten and generated two-clock writeback under isolated Xumi."""
import argparse
import json
from pathlib import Path
from shutil import copyfile, copytree
from tempfile import TemporaryDirectory

from experiments.stage78lang.replay import call, require
from experiments.stage141events.__main__ import encode, invoke, sandbox
from experiments.through172.physical.fixture import Design
from .oracle import INPUTS, OUTPUTS, audit, suite, vectors


HERE = Path(__file__).resolve().parent
ROOTS = ['--library-root', 'stdlib', '--library-root', 'lib']
CHECK = ['wiring', 'check', 'spec.json', 'write_path.xum', *ROOTS]
TOP = ['writeback.xum', '--lib', 'producer.xum', '--lib', 'write_path.xum', *ROOTS]


def change(source, old, new):
    require(source.count(old) == 1, old)
    return source.replace(old, new)


def prepare(work, exe, width):
    app = work.resolve() / 'app'
    app.mkdir()
    for name in ('writeback.xum', 'spec.json'):
        copyfile(HERE/name, app/name)
    copytree(HERE.parents[2]/'stdlib/std', app/'stdlib/std')
    copytree(HERE.parent/'lib', app/'lib')
    producer = change((HERE/'producer.xum').read_text(), 'W: pos = 4', f'W: pos = {width}')
    (app/'producer.xum').write_text(producer)
    return app, sandbox(exe.resolve(strict=True), app)


def route(app, box, width, generated):
    if generated:
        (app/'write_path.xum').unlink(missing_ok=True)
        source = call(app, *box, 'wiring', 'emit', 'spec.json', 'chain', *ROOTS)
    else:
        source = change((HERE/'hand.xum').read_text(), 'tag: uint[4]', f'tag: uint[{width}]')
    (app/'write_path.xum').write_text(source)
    return json.loads(call(app, *box, *CHECK))


def hardware_case(work: Path, exe: Path, extended: bool, generated: bool):
    width = 5 if extended else 4
    app, box = prepare(work, exe, width)
    route(app, box, width, generated)
    rows, _ = suite(width)
    pins = [(r['inputs'], r.get('expect'), None) for r in rows]
    return [*box, *TOP], Design('writeback', ('clk_src', 'clk_dst'), INPUTS, OUTPUTS, pins,
                               reset='rst_src', synchronizers=2)


def inspect(app, box, width):
    defs = json.loads(call(app, *box, *TOP, '--emit', 'ir'))['definitions']

    def child(parent, name):
        return defs[parent['instances'][name]['definition']]

    path = child(defs['writeback'], 'route')
    producer = child(defs['writeback'], 'create')
    layout = producer['signals']['dst_data']['layout']
    require(layout['name'] == 'Chunk' and layout['width'] == width+10, layout)
    fields = layout['fields']
    require([(f['name'], f['low'], f['width']) for f in fields] ==
            [('tag', 10, width), ('upper', 9, 1), ('tail', 8, 1), ('pieces', 0, 8)], fields)
    require(fields[-1]['layout'] == dict(name='Nibbles', width=8, shape=[2], element='uint[4]'), fields)
    mail, spill = child(path, 'mail'), child(path, 'spill')
    for unit in (path, mail, spill):
        for pin in ('src_data', 'dst_data'):
            require(unit['signals'][pin]['layout'] == layout, (unit['module'], pin))
    for unit in (mail, spill, child(spill, 'front')):
        require(unit['type_parameters']['T'] == layout, unit['type_parameters'])
    slot = mail['memories']['slot']
    require(slot['kind'] == 'ram' and slot['width'] == width+10 and slot['depth'] == 1
            and slot['domain'] == 'tx' and slot['read']['domain'] == 'rx'
            and slot['read']['mode'] == 'read_disjoint', slot)
    bits = json.loads(call(app, *box, 'resources', *TOP))['estimate']['state_bits']
    require(bits == {4: 71, 5: 74}[width], bits)
    return dict(layout=layout, state_bits=bits)


def replay(app, box, engine, rows):
    (app/'writes.jsonl').write_bytes(encode(rows))
    raw = call(app, *box, *TOP, '--engine', engine, '--events', 'writes.jsonl')
    trace = list(map(json.loads, raw.splitlines()))
    require(trace.pop() == dict(status='ok', engine=engine, events=len(rows), checked=len(rows)-1),
            'incomplete writeback replay')
    for i, (record, row) in enumerate(zip(trace, rows, strict=True), 1):
        require(record['event'] == i and (i == 1 or record['after'] == row['expect']),
                (i, record, row))
    return [r['after'] for r in trace]


def reject_faults(app, box, width, engine):
    path = app/'write_path.xum'
    clean = path.read_text()
    top = (app/'writeback.xum').read_text()
    blocked = vectors(width)
    (app/'blocked.jsonl').write_bytes(encode(blocked))

    def mismatch(index, signal, expected, actual):
        witness = f'E_MISMATCH: event {index} signal={signal} expected={expected} actual={actual}'
        raw = invoke([*box, *TOP, '--engine', engine, '--events', 'blocked.jsonl'], 1, witness.encode())
        prefix = list(map(json.loads, raw.splitlines()))
        require(len(prefix) == index-1 and all(r['after'] == v['expect'] for r, v in
                zip(prefix[1:], blocked[1:index-1], strict=True)), witness)
        return witness

    if width == 5:
        copyfile(HERE/'hand.xum', path)
        error = call(app, *box, 'resources', *TOP, fails=True)
        require('E_TYPE' in error and 'connect' in error, error)
        error = call(app, *box, *CHECK, fails=True)
        require('E_WIRING' in error, error)

    path.write_text(change(clean, 'drive dst.valid = spill.dst.valid', 'drive dst.valid = src.valid'))
    error = call(app, *box, *TOP, '--emit', 'ir', fails=True)
    require('E_CDC' in error and 'src.valid' in error, error)

    path.write_text(change(clean, 'MODE = 2', 'MODE = 4'))
    error = call(app, *box, *CHECK, fails=True)
    require('write_path.spill.MODE: expected 2, got 4' in error, error)
    missing = mismatch(16, 'ready', 1, 0)
    bypass = vectors(width, cut=False)
    reduced = audit(bypass, replay(app, box, engine, bypass), width, 'bypass')

    path.write_text(clean)
    (app/'writeback.xum').write_text(change(top, 'cat(item.pieces[1], item.pieces[0])',
                                           'cat(item.pieces[0], item.pieces[1])'))
    swapped = mismatch(10, 'byte_out', 0xa5, 0x5a)
    (app/'writeback.xum').write_text(top)
    call(app, *box, *CHECK)
    return dict(bypass=reduced, missing_slot=missing, swapped=swapped, crossing='E_CDC',
                stale_type='E_TYPE' if width == 5 else None)


def run(work, exe, engine, width):
    app, box = prepare(work, exe, width)
    rows, cases = suite(width)
    plan, = json.loads(call(app, *box, 'wiring', 'plan', 'spec.json', *ROOTS))['candidates']
    stages = {s['name']: s['state_bits'] for s in plan['steps']}
    require(stages == dict(mail=2*(width+10)+7, spill=width+11)
            and sum(stages.values()) == plan['estimate']['state_bits'], stages)
    report = dict(events=len(rows), stages=stages)
    for generated in (False, True):
        result = route(app, box, width, generated)
        require(result['chain']['steps'] == plan['steps']
                and result['chain']['estimate'] == plan['estimate']
                and result['checked'].keys() == plan['contract']['checks'].keys(), result)
        if generated:
            report['faults'] = reject_faults(app, box, width, engine)
        structure = inspect(app, box, width)
        metadata = result['chain']['payload']
        require(metadata == plan['payload'] and metadata['layout'] == structure['layout']
                and metadata['parameters']['W'] == width and metadata['port'] == 'dst.data', metadata)
        require(report.setdefault('structure', structure) == structure, 'different typed layouts')
        outputs = replay(app, box, engine, rows)
        history = {name: audit(rows[span], outputs[span], width, name) for name, span in cases.items()}
        require(report.setdefault('history', history) == history, 'different writeback histories')
        first = next(o['tag_out'] for o in outputs[1:] if o['valid'])
        require(first == {4: 1, 5: 17}[width], first)
        report['first_tag'] = first
    return report


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('compiler', type=Path)
    cli.add_argument('--jit', type=Path)
    args = cli.parse_args()
    report = dict(engines=[], samples={})
    for engine, exe in (('interpreter', args.compiler), ('orc', args.jit)):
        if exe:
            report['engines'].append(engine)
            for width in (4, 5):
                with TemporaryDirectory() as tmp:
                    result = run(Path(tmp), exe, engine, width)
                require(report['samples'].setdefault(width, result) == result, engine)
    require(report['samples'][4]['history'] == report['samples'][5]['history'],
            'ticket extension changed the schedule or committed words')
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
