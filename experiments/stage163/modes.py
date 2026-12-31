"""Host-side cross-checks for feedback, masked RAM and optional SAT."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.stage96.runner import equal
from experiments.stage134properties.isolated import sandbox


def audit(work, compiler, solver):
    (work/'prefixes').mkdir()
    run = sandbox(work, compiler)

    def plan(old, new, tests, probes=()):
        spec = dict(tests=tests, probes=probes,
                    mutants=[dict(name='fault', file='top.xum', changes=[[old, new]])])
        (work/'plan.json').write_text(json.dumps(spec))

    args = ['mutants', 'top.xum', '--plan', 'plan.json']

    def replay(code, status):
        result = run(*args, codes=(code,))
        mutant = json.loads(result)['mutants']['fault']
        equal(mutant['status'], status, 'verdict')
        (work/'record').write_text(result)
        restored = json.loads(run(*args, '--replay', 'record'))
        equal(restored['status'], 'reproduced', 'offline replay')
        return mutant

    # The feedback follows the corrupted B payload. A pre-recorded echo of
    # the old ticket (34) would instead leave the transaction outstanding.
    bench = Path('experiments/stage146')
    (work/'top.xum').write_bytes((bench/'dispatcher.xum').read_bytes())
    (work/'return.toml').write_bytes((bench/'return.toml').read_bytes())
    plan('done_b ? b :', 'done_b ? b ^ 1 :', [dict(name='feedback', bench='return.toml')])
    fail = replay(0, 'detected')['tests']['feedback']
    short = fail['reduced']['trace']
    equal((fail['first']['step'], len(short), short[-1]['inputs']['ticket']), (12, 4, 35),
          'feedback and reduced witness')
    print('feedback: source 12, reduced 4, ticket 35')

    # Start with 2, overwrite only the low bit with 1. After the read edge
    # the result must be 3. An unmasked write stores 1, still correct on bit 0.
    ram = Path('experiments/stage152')
    (work/'top.xum').write_bytes((ram/'cell.xum').read_bytes())
    calendar = json.loads((ram/'cell.json').read_text())
    (work/'whole').write_text(json.dumps(calendar))
    events = []
    for index, row in enumerate(calendar['events'], 1):
        frame = dict(row['inputs'], data={4: 2, 6: 1}.get(index, 0))
        event = dict(inputs=frame)
        if index > 1:
            event['expect'] = {'q': 3 if index >= 7 else 0}
        events.append(json.dumps(event))
    (work/'trace').write_text('\n'.join(events) + '\n')
    del calendar['events'][6]['expect'], calendar['events'][6]['mask']
    (work/'low').write_text(json.dumps(calendar))
    plan('save,mask)', 'save,3)', [dict(name='low', calendar='low')],
         [dict(name='all', calendar='whole'), dict(name='trace', events='trace')])
    fail = replay(1, 'missed')
    equal(fail['exposed_by'], ['all', 'trace'], 'two probes, one missed fault')
    proof = fail['probes']['all']
    first = fail['probes']['trace']['first']
    equal((proof['failed_paths'], proof['paths'], proof['witness']['step']), (8, 16, 7), 'mask')
    equal((first['index'], first['expected'], first['actual']), (7, 3, 1), 'individual trace')
    print('mask: 8/16 paths, event 7, q=1 instead of 3')

    if solver:
        solve = sandbox(work, compiler, solver=solver)
        (work/'top.xum').write_text('module check_bit(in a: bit, out q: bit) { drive q = a }')
        (work/'zero').write_text('{"inputs":{"a":0},"expect":{"q":0}}')
        plan('= a', '= !(!a)', [dict(name='zero', sim='zero')])
        equal(json.loads(run(*args, codes=(3,)))['mutants']['fault']['status'], 'unknown', 'sample')
        proof = [*args, '--yosys', '/usr/bin/yosys']
        equal(json.loads(solve(*proof))['equivalent'], ['fault'], 'combinational proof')
        limited = json.loads(solve(*proof, '--timeout', '0.000000001', codes=(3,)))
        equal(limited['mutants']['fault']['status'], 'timeout', 'solver budget')
        print('double inversion: unknown by sampling, equivalent by SAT, timeout at 1 ns')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('compiler', type=Path)
    parser.add_argument('--yosys', type=Path)
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        audit(Path(tmp), args.compiler.resolve(strict=True), args.yosys)
