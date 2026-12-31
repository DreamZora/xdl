"""Replay the public fault matrix with only xumi (and optionally Yosys) in the guest."""
import argparse
from collections import Counter
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.stage96.runner import equal
from experiments.stage107.__main__ import write_rows
from experiments.stage134properties.isolated import sandbox
from experiments.stage156hold.oracle import TASKS, rows
from .baseline import design, prepare


def save(work, name, content):
    (work/name).write_text(json.dumps(content) + '\n')


def vector(name):
    case = dict(name=name, sim=name+'.jsonl')
    if name.startswith('hidden'):
        case['params'] = {'W': int(name.removeprefix('hidden'))}
    return case


def audit(task, work, run, expected, cases):
    hidden = [f'hidden{w}' for w in TASKS[task][1]]
    all_tests = ['public', 'directed', *hidden]
    suites = {
        'public': ['public'],
        'standalone': ['public'],
        'all_original': ['public', *hidden],
        'directed_full': ['directed'],
        'multi': ['directed', 'hidden1'],
    }
    # Every test not in the current suite acts as an independent probe.
    # Finding a fault there must not increase the reported detection count.
    cmd = ['mutants', *design(task), '--plan', 'plan.json']
    totals = Counter()
    for mode, selected in suites.items():
        plan = dict(mutants=[dict(name=name, **edit) for name, edit in cases.items()],
                    tests=[vector(t) for t in selected],
                    probes=[vector(t) for t in all_tests if t not in selected])
        if mode != 'public':
            plan.update(limits={'register_bits': int(expected['correct']['bits'])},
                        wiring='wiring.json')
        save(work, 'plan.json', plan)
        caught = {name for name in cases if int(expected[name][mode])}
        code = 1 if len(caught) != len(cases) else 0
        report = json.loads(run(*cmd, codes=(code,)))
        equal(report['format'], 'xumi-mutants-v1', mode)
        equal(set(report['mutants']), set(cases), mode)
        equal(set(report['detected']), caught, mode)
        for test in all_tests:
            ref = report['reference']['tests' if test in selected else 'probes'][test]
            equal((ref['status'], ref['rows']), ('passed', 257 if test in hidden else 6),
                  (mode, task, 'reference', test))
        if mode != 'public':
            equal(report['reference']['wiring']['status'], 'matched', task)
            equal(report['reference']['budget']['violations'], [], task)
        missed = set()
        unresolved = set()
        for name, item in report['mutants'].items():
            spec = expected[name]
            checks = {t for t in selected if int(spec[t])}
            probes = {t for t in all_tests if t not in selected and int(spec[t])}
            if mode != 'public':
                equal(item['budget']['metrics']['register_bits'], int(spec['bits']), name)
                if int(spec['wiring']):
                    checks.add('@wiring')
                if int(spec['over']):
                    checks.add('@budget')
            equal(set(item['detected_by']), checks, (mode, name))
            equal(set(item['exposed_by']), probes, (mode, name))
            if checks:
                status = 'detected'
                totals[mode] += 1
            elif probes:
                status = 'missed'
                missed.add(name)
            else:
                status = 'unknown'
                unresolved.add(name)
            equal(item['status'], status, (mode, name))
            equal(name in caught, bool(checks), (mode, name))
            for test in all_tests:
                record = item['tests' if test in selected else 'probes'][test]
                index = int(spec[test])
                equal(record['status'], 'failed' if index else 'passed', (mode, name, test))
                if index:
                    equal(record['first']['index'], index, (mode, name, test))
        equal(set(report['missed']), missed, mode)
        equal(set(report['unresolved']), unresolved, mode)
        if missed:
            print(task, mode, 'missed', *sorted(missed))
        if mode == 'all_original' and task == 'press':
            replay_stall(work, cmd, run, report, cases['hold_during_clear'])
    return totals


def replay_stall(work, cmd, run, report, change):
    witness = report['mutants']['hold_during_clear']['probes']['directed']
    first = witness['first']
    equal((first['index'], first['phase'], first['signal'], first['expected'], first['actual']),
          (5, 'after', 'yr', 0, 14), 'original priority failure')
    reduced = witness['reduced']
    save(work, 'report.json', report)
    equal(json.loads(run(*cmd, '--replay', 'report.json'))['status'], 'reproduced', 'replay')
    # Use the ordinary simulator, independently of the native report reader.
    write_rows(work, reduced['rows'], 'short.jsonl')
    short = design('press') + ['--sim', 'short.jsonl']
    good = json.loads(run(*short).splitlines()[-1])
    equal(good['checked'], len(reduced['rows']), 'reduced reference')
    old, new = change['changes'][0]
    (work/'bad.xum').write_text((work/change['file']).read_text().replace(old, new))
    # The regular CLI reports mismatch details on stderr. Use V1 to retain them.
    request = dict(version=1, top=short[0], libs=['bad.xum', 'sample_delay.xum'], sim='short.jsonl')
    failed = json.loads(run('--session-v1', codes=(1,), data=json.dumps(request)+'\n'))
    failure = failed['diagnostic']['event']
    equal(failure, reduced['first'], 'reduced fault')
    equal(failure, dict(first, index=4), 'same earlier mismatch')
    equal(reduced['indices'], [1, 3, 4, 5], 'retained samples')
    equal(any(r['inputs']['clear'] and not r['inputs']['er'] for r in reduced['rows']),
          True, 'stall guard')
    print('priority witness', first['index'], '->', failure['index'], reduced['indices'])


def sat(task, compiler, solver, work, run, expected, cases):
    solve = sandbox(work, compiler, solver=solver)
    totals = Counter()
    save(work, 'sat.json', dict(tests=[dict(name='initial', sim='reset.jsonl')],
                                mutants=[dict(name=name, **edit) for name, edit in cases.items()]))
    for width, key in [(TASKS[task][1][1], 'sat_default'), (1, 'sat_1')]:
        write_rows(work, rows(task, width)[:1], 'reset.jsonl')
        cmd = ['mutants', *design(task), '-P', f'W={width}', '--plan', 'sat.json']
        report = json.loads(solve(*cmd, '--yosys', '/usr/bin/yosys', '--depth', '6', codes=(1,)))
        for name in cases:
            item = report['mutants'][name]
            status = expected[name][key]
            equal(item['sat']['status'], status, (name, width))
            equal(item['detected_by'], [], (name, 'reset'))
            if status == 'counterexample':
                equal(item['status'], 'missed', (name, width))
                totals[key] += 1
        save(work, 'solver.json', report)
        replay = json.loads(run(*cmd, '--replay', 'solver.json'))
        equal((replay['status'], replay['solver_invoked'], replay['witnessed_mutants']),
              ('reproduced', False, totals[key]), 'replay without solver')
    return totals


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('compiler', type=Path)
    parser.add_argument('--yosys', type=Path)
    args = parser.parse_args()
    compiler = args.compiler.resolve(strict=True)
    summary = Counter()
    for task in TASKS:
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            expected, cases = prepare(task, work)
            (work/'prefixes').mkdir()
            run = sandbox(work, compiler)
            summary.update(audit(task, work, run, expected, cases))
            if args.yosys:
                summary.update(sat(task, compiler, args.yosys, work, run, expected, cases))
    counts = dict(public=6, standalone=8, all_original=11, directed_full=11, multi=12)
    if args.yosys:
        counts.update(sat_default=9, sat_1=10)
    equal(dict(summary), counts, 'detections')
    print(json.dumps(summary))
