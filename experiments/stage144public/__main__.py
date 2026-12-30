"""Replay array consumers against independent byte-for-byte field models."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.stage78lang.replay import call, require
from experiments.stage92.delay import Case
from experiments.stage141events.__main__ import sandbox
from experiments.stage141hold.__main__ import compare, encode, run, trace
from experiments.stage143memory.__main__ import planes, samples, values
from experiments.stage143memory.hardware import hardware

from .oracle import cases

HERE = Path(__file__).parent.resolve()


def materialize(work, compiler, top, variant, params):
    source = top + '.xdl'
    flags = [item for key, value in params.items() for item in ('-P', f'{key}={value}')]
    if variant == 'templates':
        (work/(source + '.in')).write_text((HERE/variant/(source + '.in')).read_text())
        expand = [compiler, 'expand', source + '.in', '-o', source, '--compile', *flags]
        call(work, *expand)
        info = json.loads(call(work, *expand, '--check'))
        require(info['checked'] and info['compiled'] and info['parameters'] == params, info)
        return [source]
    (work/source).write_text((HERE/variant/source).read_text())
    return [source, *flags]


def snapshots(work, runner, args, rows, engine):
    events = [dict(inputs=pins, expect=values(bits)) for pins, bits in rows]
    results = run(work, [*runner, *args, '--events', '-', '--engine', engine, '--known-bits'],
                  encode(events))
    want = [dict(event=i, after=planes(bits)) for i, (_, bits) in enumerate(rows, 1)]
    want.append(dict(status='ok', engine=engine, events=len(rows), checked=len(rows)))
    compare(results, want)
    # Implicit edges start at the first reset. All previous cold-fill bits
    # were checked in the event trace, never coerced to zeros.
    start = next(i for i, (inputs, _) in enumerate(rows) if inputs['rst'])
    simple = list(samples(rows[start:]))
    text = encode(simple)
    results = run(work, [*runner, *args, '--sim', '-', '--engine', engine], text)
    compare(results, trace(simple, 'sim', engine))
    (work/'vectors').write_text(text)
    return len(simple)


def sites(work, compiler, args, top, params):
    graph = json.loads(call(work, compiler, *args, '--emit', 'ir'))
    mapping = json.loads(call(work, compiler, *args, '--emit', 'map'))
    if top == 'window':
        names = [f'tap$gen${r}${c}' for r in range(params['R']) for c in range(params['C'])]
        field, expected_shape = 'tile', [params['R'], params['C']]
    else:
        names = [f'selected$gen${i}' for i in range(params['N'])]
        field, expected_shape = 'view', [params['N']]
    element = graph['signals'][field]['layout']
    require(element['shape'] == expected_shape, element)
    source = (work/args[0]).read_text().splitlines()
    for name in names:
        signal = graph['signals'][name]
        require(signal['layout'] == element['element_layout'], name)
        site = mapping['definitions'][top]['signals'][name]
        require(site['source'] == signal['at'] and name.split('$')[0] in
                source[site['source']['line'] - 1], name)
        for fmt in ('sv', 'v'):
            require(site[fmt]['name'] == name, (fmt, name, site))
    return dict(elements=len(names), nodes=len(graph['nodes']),
                node_bits=sum(node['width'] for node in graph['nodes']))


def fault(work, runner, args, top, params, engine):
    original = (work/args[0]).read_text()
    if top == 'window':
        old, new = 'history[r][c + 1]', 'history[r][c]'
    else:
        old, new = '3,0,4,1,1,5', '2,0,4,1,1,5'
    require(original.count(old) == 1, old)
    good = dict(version=1, top=args[0], params=params if len(args) > 1 else {},
                engine=engine, sim='vectors', emit=['sv', 'v', 'rtlil', 'gates'])
    changed = dict(good, overlays={'/case/' + args[0]: original.replace(old, new)})
    queries = [good, changed, good]
    if 'array_collect' in original:
        if top == 'window':
            mutant = original.replace('for c in C', 'for c in C - 1')
            code, coordinate = 'E_NAME', 'tap[0][2]'
        else:
            mutant = original.replace('= bit_at(permit', '= pack(bit_at(permit').replace(
                ': Report.zero', ': Report.zero)')
            code, coordinate = 'E_TYPE', 'selected[0]'
        queries.extend([dict(good, overlays={'/case/' + args[0]: mutant}), good])
    replies = run(work, [*runner, '--session-v1'], encode(queries), 1)
    require(len(replies) == len(queries), 'incomplete reply')
    first, rejected = replies[:2]
    for undo in replies[2::2]:
        require(first['ok'] and undo['ok'] and first['artifacts'] == undo['artifacts']
                and first['trace'] == undo['trace'], 'undo')
    if len(replies) == 5:
        diag = replies[3]['diagnostic']
        require(not replies[3]['ok'] and diag['code'] == code and coordinate in diag['message'], diag)
    require(not rejected['ok'] and rejected['diagnostic']['code'] == 'E_MISMATCH', rejected.keys())
    event = rejected['diagnostic']['event']
    require(len(rejected['trace']) == event['index'] - 1, event)
    return [event[key] for key in ('index', 'phase', 'signal', 'expected', 'actual')]


def check(compiler, top, params, inputs, outputs, rows, variant, simulate_only, engines):
    with TemporaryDirectory() as directory:
        work = Path(directory)
        args = materialize(work, compiler, top, variant, params)
        runner = sandbox(compiler, work)
        result = dict(top=top, variant=variant, params=params, events=len(rows))
        key = next(iter(outputs))
        result['partial'] = sum('x' in seen[key] and len(set(seen[key])) > 1 for _, seen in rows)
        result.update(sites(work, compiler, args, top, params))
        for engine in engines:
            result['samples'] = snapshots(work, runner, args, rows, engine)
            if params.get('C', 0) == 3 or params.get('N', 0) == 5:
                first = fault(work, runner, args, top, params, engine)
                want = ([5, 'after', 'tile', 3345952, 3149312] if top == 'window' else
                        [3, 'before', 'view', 14481443, 14481642])
                require(first == want, (top, engine, first))
                result[engine] = first
        if not simulate_only:
            case = Case(top, top, (work/args[0]).read_text(), inputs, outputs, params, rows, {})
            result['cells'] = hardware(work, [compiler, *args], case)
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('compiler', type=Path)
    parser.add_argument('--baseline', action='store_true', help='prior compiler: omit array_collect')
    parser.add_argument('--interpreter-only', action='store_true')
    parser.add_argument('--simulation-only', action='store_true')
    args = parser.parse_args()
    exe = args.compiler.resolve(strict=True)
    engines = ['interpreter'] if args.interpreter_only else ['interpreter', 'orc']
    variants = ('plain', 'templates') if args.baseline else ('plain', 'templates', 'collect')
    for case in cases():
        reference = None
        for variant in variants:
            details = check(exe, *case, variant, args.simulation_only, engines)
            if 'orc' in details:
                require(details['interpreter'] == details['orc'], details)
            if reference:
                for key in ('samples', 'elements', 'cells', 'orc'):
                    require(reference.get(key) == details.get(key), (key, reference, details))
            reference = details
            print(json.dumps(details, sort_keys=True), flush=True)


if __name__ == '__main__':
    main()
