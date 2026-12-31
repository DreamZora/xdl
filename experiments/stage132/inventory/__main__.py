"""Run from the checkout root; only this host-side oracle needs Python."""
import argparse
import json
from dataclasses import replace as changed
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.iteration.standalone import isolated_run
from experiments.stage78lang.replay import call, require, word
from experiments.stage92.delay import Case, replace
from experiments.stage108hold.device import mapped
from experiments.stage132.hold import edit
from . import oracle, public

HERE = Path(__file__).resolve().parent
OUTPUTS = dict(item=10, blocked=1)
INPUTS = dict(clk=1, rst=1, wa=3, we=1, change=10, mask=10, re=1, ra=3)
EDITS = dict(read_old=('read_new', 'read_old'),
             write_all=('we, mask)', 'we, 1023)'),
             no_hold=('ra, re)', 'ra, 1)'),
             ignore_busy=('latest.busy & ', ''))


def vector_file(rows):
    return ''.join(json.dumps(row, separators=(',', ':')) + '\n' for row in rows)


def job(source, depth, vectors):
    rows = []
    for vector in vectors:
        for clk, key in enumerate(('before', 'expect')):
            pins = dict(clk=clk, **vector['inputs'])
            outputs = {pin: word(vector[key][pin], w) if key in vector else 'x' * w
                       for pin, w in OUTPUTS.items()}
            rows.append((pins, outputs))
    return Case('inventory', 'inventory', source, INPUTS, OUTPUTS, dict(D=depth), rows, {})


def first_change(depth, fault, vectors):
    faulty = oracle.vectors(depth, fault)
    for i, (expected, actual) in enumerate(zip(vectors, faulty, strict=True), 1):
        for phase in ('before', 'expect'):
            for pin, value in expected.get(phase, {}).items():
                if actual[phase][pin] != value:
                    return dict(kind='sample', index=i, signal=pin, inputs=expected['inputs'],
                                phase='before' if phase == 'before' else 'after',
                                expected=value, actual=actual[phase][pin])
    raise ValueError(f"untested fault: {fault}")


def structural(run, source, path, args, expected):
    command = ('memory', *args, '--check', 'contract.json')
    bank = expected['banks'][0]
    matched = json.loads(run(*command))
    require(matched['status'] == 'matched' and matched['checked'] == 1, matched)
    ir = json.loads(run(*args, '--emit', 'ir'))
    read = ir['memories']['bins']['read']['result']
    for pin in ('change', 'item', read):
        require(ir['signals'][pin]['layout'] == bank['word']['layout'], pin)

    # All names remain valid when two fields swap positions in the word.
    for field, old, new in (
            ('word', 'busy: bit, aisle: uint[3]', 'aisle: uint[3], busy: bit'),
            ('read', 'read_new', 'read_old'),
            ('write', 'we, mask)', 'we)')):
        path.write_text(replace(source, old, new))
        report = json.loads(run(*command, status=2))
        difference, = report['differences']
        require(report['status'] == 'mismatch'
                and difference['field'] == field and difference['path'] == 'inventory.bins'
                and difference['expected'] == bank[field] and difference['actual'] != bank[field],
                report)
        path.write_text(source)
        require(json.loads(run(*command)) == matched, field)


def exercise(compiler, depth):
    vectors = list(oracle.vectors(depth))
    report = dict(cycles=len(vectors), faults={}, costs={}, hx8k={})
    if depth == 5:
        require(vector_file(vectors[:14]) == (HERE/'short.jsonl').read_text(), 'short input')
    contract = json.loads((HERE/'contract.json').read_text())
    contract['banks'][0]['depth'] = depth
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        path = work / 'inventory.xum'
        args = (path.name, '-P', f'D={depth}')
        run = isolated_run(work, compiler)
        (work/'contract.json').write_text(json.dumps(contract))
        (work/'trace.jsonl').write_text(vector_file(vectors))
        sim = (*args, '--sim', 'trace.jsonl')
        for arm in ('packed', 'inventory'):
            source = (HERE/f'{arm}.xum').read_text()
            path.write_text(source)
            typed = arm == 'inventory'
            label = 'typed' if typed else 'packed'
            case = job(source, depth, vectors)
            report['costs'][label] = public.replay(work, [compiler, *args], case)
            # Raw HX8K flip-flops power up at zero. The generic model must
            # still have unknown data before the first reset edge.
            startup = (case.rows[0][0], dict(item='0' * 10, blocked='0'))
            report['hx8k'][label] = mapped(work, changed(case, rows=[startup, *case.rows[1:]]))
            trace = run(*sim)
            require(json.loads(trace.splitlines()[-1]) == dict(engine='interpreter',
                    status='ok', checked=len(vectors), samples=len(vectors)), arm)

            wrong = replace(source, 'in change: Location', 'in change: Copy')
            wrong = replace(wrong, '    sync',
                            '    struct Copy { busy: bit, aisle: uint[3], offset: sint[6] }\n    sync')
            path.write_text(wrong)
            if typed:
                error = call(work, compiler, *args, '--emit', 'ir', fails=True)
                require(':11:24: E_TYPE:' in error and 'Location' in error and 'Copy' in error, error)
                report['wrong_type'] = error
                run(*args, '--emit', 'sv', error='E_TYPE')
            else:
                require(run(*sim) == trace, 'packed mismatched input')
            path.write_text(source)
            require(run(*sim) == trace, 'type recovery')
            if not typed:
                raw = json.loads(run('memory', *args, '--check', 'contract.json', status=2))
                require([d['field'] for d in raw['differences']] == ['word'], raw)
                continue

            structural(run, source, path, args, contract)
            for fault in oracle.FAULTS:
                expected = first_change(depth, fault, vectors)
                path.write_text(replace(source, *EDITS[fault]))
                request = dict(version=1, top=path.name, params=dict(D=depth), sim='trace.jsonl')
                failed = json.loads(run('--session-v1', data=vector_file([request]).encode(), status=1))
                diag = failed['diagnostic']
                prefix = list(map(json.loads, trace.splitlines()[:expected['index'] - 1]))
                require(diag['code'] == 'E_MISMATCH' and failed['trace'] == prefix
                        and diag['event'] == expected,
                        (fault, expected, diag))
                report['faults'][fault] = expected
                path.write_text(source)
                require(run(*sim) == trace, fault)
    return report


def resize(compiler):
    # Address 7 now exists. The old trace must fail at the first use of it.
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        for name in ('inventory.xum', 'short.jsonl'):
            (root / name).write_bytes((HERE / name).read_bytes())
        run = isolated_run(root, compiler)
        edits = [dict(version=1, top='inventory.xum', params=dict(D=d), sim='short.jsonl',
                      emit=['ir', 'sv', 'v', 'rtlil', 'gates']) for d in (5, 5, 8, 5)]
        rows = run('--session-v1', data=vector_file(edits).encode(), status=1)
        cold, hot, failed, back = map(json.loads, rows.splitlines())
        require(hot['plan_reused'] and not back['plan_reused'], 'resize invalidation')
        for key in ('artifacts', 'trace'):
            require(cold[key] == hot[key] == back[key], key)
        error = failed['diagnostic']
        event = error['event']
        require(error['code'] == 'E_MISMATCH' and event['signal'] == 'item'
                and (event['index'], event['expected'], event['actual']) == (14, 0, 1023), error)
        return event


def tickets(compiler):
    expected = json.loads((HERE.parent / 'hold/results.json').read_bytes())['answers']
    for arm, record in expected.items():
        require(edit.score(compiler, arm) == record, ('ticket replay', arm))
    return sorted(expected)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('compiler', type=Path)
    compiler = parser.parse_args().compiler.resolve(strict=True)
    data = {'public': public.check(compiler), 'resize': resize(compiler), 'tickets': tickets(compiler),
            'inventory': {d: exercise(compiler, d) for d in oracle.DEPTHS}}
    print(json.dumps(data, sort_keys=True, indent=2))


if __name__ == '__main__':
    main()
