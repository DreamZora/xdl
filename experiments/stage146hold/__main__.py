"""Check reactive stimuli, all observations, cross bins, witnesses and restoration."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.stage141events.__main__ import require, sandbox
from experiments.stage141hold.__main__ import run
from .oracle import Desk, HERE, pulses

PREFIX = list(pulses())
FAULTS = {'fifo': (11, 8, 3, 18), 'late': (12, 8, 3, 2), 'rare': (46, 43, 29, 28)}


def stimulus(source, observed, prev, original):
    # Model the exact directed prefix and suffix. In the random phase only the
    # independent choices come from the trace: no DUT output is used as truth.
    expected = dict(rst=0, clear=0, send_job=0, urgent=0, code=0, grant=1,
                    receipt=prev['ticket'])
    if source <= len(PREFIX):
        expected.update(PREFIX[source-1])
    elif source <= len(PREFIX) + 256:
        for field in ('send_job', 'urgent', 'grant', 'code'):
            value = observed[field]
            require(1 <= value <= 31 if field == 'code' else value in (0, 1), (field, value))
            if original:
                require(value == original[source-1]['inputs'][field], (source, field))
            expected[field] = value
    else:
        expected.update(grant=prev['shown'])
    require(observed == expected, (source, observed, expected))


def audit(report, fault=None, original=None):
    trace = report['trace']
    limit = FAULTS[fault][0] if fault else 286
    indices = [r['source_step'] for r in trace]
    require(report['steps'] == len(indices), indices)
    if original:
        require(len(indices) < limit and indices == sorted(set(indices)), indices)
        require(indices[0] == 1 and indices[-1] == limit, indices)
    else:
        require(indices == list(range(1, limit+1)), indices)
    model = Desk(fault)
    prev = dict(ticket=0, shown=0)
    hits = {k: [[] for _ in range(4)] for k in ('admission', 'respond')}
    accepted = delivered = cancelled = 0
    pending = []
    first = None
    for i, row in enumerate(trace, 1):
        require(row['step'] == i and first is None, i)
        src, pins = row['source_step'], row['inputs']
        stimulus(src, pins, prev, original)
        before, prev = model.cycle(pins, src)
        require((row['before'], row['after']) == (before, prev), (src, row, before, prev))
        if not pins['rst']:
            if pins['send_job']:
                hits['admission'][pins['urgent']*2 + before['available']].append(i)
            if before['shown'] and not pins['clear']:
                hits['respond'][pins['grant']*2 + before['served']].append(i)
        if pins['rst'] or pins['clear']:
            cancelled += len(pending)
            pending.clear()
        elif before['retired']:
            value = before['result']
            require(pending, (src, 'unexpected retirement'))
            selected = 0 if fault == 'fifo' else next(
                (pos for pos, (_, tag) in enumerate(pending) if tag == value), 0)
            origin, tag = pending[selected]
            if tag == value:
                delivered += 1
                pending.pop(selected)
            else:
                first = dict(step=i, source_step=src, accepted_at=origin, kind='mismatch',
                             score='tickets', expected=[tag], actual=[value])
        elif before['available'] and pins['send_job']:
            accepted += 1
            pending.append((src, pins['code']))
    totals = dict(accepted=accepted, delivered=delivered, cancelled=cancelled, pending=len(pending))
    require(report['scores'] == {'tickets': totals}, (report['scores'], totals))
    require(report['first'] == first, (report['first'], first))
    if fault:
        require(report['status'] == 'failed' and first is not None, report['status'])
        require((first['source_step'], first['accepted_at'], first['expected'][0],
                 first['actual'][0]) == FAULTS[fault], first)
    else:
        require(report['status'] == 'sampled' and not pending and cancelled == 3, totals)
    for key, group in hits.items():
        if not fault:
            require(all(group), (key, group))
        want = [dict(values=list(divmod(i, 2)), hits=len(t), first=t[0] if t else None)
                for i, t in enumerate(group)]
        require(report['crosses'][key] == want, (key, report['crosses'][key], want))


def verify(work, cmd, engine):
    def bench(source, plan, status, *options):
        report, = run(work, [*cmd, 'bench', source, '--plan', plan, '--engine', engine, *options],
                      '', status)
        if status == 2:
            require(report['status'] == 'error' and 'E_BENCH' in report['error'], report)
        else:
            require(report['engine'] == engine and report['seed'] == 146, report.keys())
        return report

    good = bench('desk.xum', 'desk.toml', 0)
    audit(good)
    print(engine, good['steps'], good['scores'], flush=True)
    idle = bench('desk.xum', 'idle.toml', 3)
    require(idle['status'] == 'uncovered' and idle['first'] is None and
            idle['steps'] == 286 and not any(idle['scores']['tickets'].values()), idle['scores'])

    for fault in FAULTS:
        source = 'desk.xum' if fault == 'fifo' else fault+'.xum'
        plan = 'fifo.toml' if fault == 'fifo' else 'desk.toml'
        bad = bench(source, plan, 1, '--shrink')
        audit(bad, fault)
        reduced = bad['reduced']
        audit(reduced, fault, bad['trace'])
        retained = [r['source_step'] for r in reduced['trace']]
        echo_changes = [(r['source_step'], r['inputs']['receipt']) for r in reduced['trace']
                        if bad['trace'][r['source_step']-1]['inputs']['receipt'] != r['inputs']['receipt']]
        if fault == 'rare':
            require(echo_changes, retained)
        print(engine, fault, 'witness', retained, 'recalculated echoes', echo_changes)
        witness = work / 'report.json'
        witness.write_text(json.dumps(bad))
        restored = bench(source, plan, 0, '--replay', 'report.json')
        require(restored == dict(bad, reproduced=True), restored.keys())
        bench('desk.xum', 'desk.toml', 2, '--replay', 'report.json')
        reduced['trace'][-1]['inputs']['receipt'] ^= 1
        witness.write_text(json.dumps(bad))
        bench(source, plan, 2, '--replay', 'report.json')
    require(bench('desk.xum', 'desk.toml', 0) == good, 'same-seed recovery')
    return good['trace']


def prepare(work):
    dut = (HERE/'desk.xum').read_text()
    plan = (HERE/'desk.toml').read_text()
    (work/'desk.xum').write_text(dut)
    (work/'desk.toml').write_text(plan)
    (work/'fifo.toml').write_text(plan.replace('"any"', '"fifo"'))
    # Remove crosses too so zero delivery alone must rule out success.
    idle = plan.split('[[cross]]')[0].replace('send_job=1', 'send_job=0')
    (work/'idle.toml').write_text(idle.replace('send_job={choose=[0,1]}', 'send_job=0'))
    for fault, condition in [('late', '(visible & !rush)'), ('rare', '(tag == 29)')]:
        value = f'drive result = (completed & {condition}) ? tag ^ 1 : tag'
        (work/f'{fault}.xum').write_text(dut.replace('drive result = tag', value))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('compiler', type=Path)
    parser.add_argument('--orc', action='store_true', help='also run the ORC backend')
    args = parser.parse_args()
    with TemporaryDirectory() as folder:
        root = Path(folder)
        prepare(root)
        command = sandbox(args.compiler.resolve(strict=True), root)
        standard = verify(root, command, 'interpreter')
        if args.orc:
            require(verify(root, command, 'orc') == standard, 'different generated inputs')
