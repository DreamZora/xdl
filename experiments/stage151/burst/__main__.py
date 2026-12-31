"""Exercise the optional AXI4 target, its passive monitor and local RAM."""
import argparse
import json
from pathlib import Path
from shutil import copyfile, copytree
from tempfile import TemporaryDirectory

from experiments.r6c.protocol import check as channels
from experiments.stage78lang import require, word
from experiments.stage92.delay import Case
from experiments.stage141events.__main__ import sandbox
from experiments.stage141hold.__main__ import compare, encode, run, trace
from experiments.stage143memory.hardware import hardware

from .oracle import INS, OUTS, traffic

HERE = Path(__file__).resolve().parent
ARGS = ['store.xum', '--library-root', 'lib', '--image', 'WORDS=words.hex']
LIB = 'lib/io/'


def response_faults(work, cmd, engine):
    idle = dict(rst=0, bvalid=0, bready=0, bid=0, bresp=0, rvalid=0,
                rready=0, rid=0, rresp=0, rlast=0, rdata=0)
    rows = []
    for offered, bad in [
            (dict(bvalid=1), dict(bvalid=0)),
            (dict(bvalid=1), dict(bid=1)),
            (dict(rvalid=1), dict(rdata=3)),
            (dict(rvalid=1), dict(rlast=1)),
            (dict(rvalid=1), dict(rvalid=0)),
            (dict(), dict(bvalid=1, bresp=1)),
            (dict(), dict(rvalid=1, rresp=1))]:
        for pins, fault in [(dict(rst=1), 0), (offered, 0), (offered | bad, 1), (dict(), 1)]:
            rows.append(dict(inputs=idle | pins, expect=dict(violated=fault)))
    result = run(work, [*cmd, LIB+'response_watch.xum', '--engine', engine, '--sim', '-'],
                 encode(rows))
    require(result[-1] == dict(engine=engine, status='ok', checked=len(rows), samples=len(rows)),
            result[-1])
    return len(rows)


def mutations(work, cmd, engine, rows, reference):
    target = LIB + 'target.xum'
    faults = [
        ('read_order', target, 'prefer_new & (ra_id != rb_id)', 'prefer_new'),
        ('write_order', target, 'prefer_new & (wa_id != wb_id)', 'prefer_new'),
        ('wrong_id', target, 'from_b ? wb_id : wa_id', 'from_b ? wa_id : wb_id'),
        ('cross_page', LIB + 'descriptor.xum', '& in_page &', '&'),
        ('wrong_mask', 'store.xum', 'cat(m1, m0)', 'cat(m0, m1)'),
        ('extra_write', target, 'let store = ', 'let store = (!wa & !wb & wvalid) | '),
    ]
    base = dict(version=1, engine=engine, top='store.xum', library_roots=['lib'],
                images=dict(WORDS='words.hex'), sim='vectors.jsonl')
    expected = trace(rows, 'sim', engine)
    requests = [base]
    for name, path, old, new in faults:
        src = (work/path).read_text()
        require(src.count(old) == 1, old)
        edited = dict(base, overlays={'/case/'+path: src.replace(old, new)})
        requests.extend([edited, base])
        if name == 'extra_write':
            # Observe real commits without stopping on the first combinational difference.
            (work/'lead.jsonl').write_text(encode(dict(inputs=r['inputs']) for r in rows[:28]))
            duplicate, = run(work, [*cmd, '--session-v1'], encode([dict(edited, sim='lead.jsonl')]))
            require(duplicate['ok'], duplicate.get('diagnostic'))
            seen = duplicate['trace'][25:28]
            require([r['before']['wready'] for r in seen] == [0, 0, 1], 'wrong stall window')
            require([r['after']['writes'] for r in seen] == [6, 7, 8], 'missing duplicate')
            require([r['expect']['writes'] for r in rows[25:28]] == [5, 5, 6], 'lost witness')
    requests.append(base)
    replies = run(work, [*cmd, '--session-v1'], encode(requests), 1)
    require(len(replies) == len(requests), 'lost replies')
    for reply in [*replies[::2], replies[-1]]:
        require(reply['ok'], reply.get('diagnostic'))
        compare(reply['trace'], expected)
    require(replies[-1]['plan_reused'], 'cold after clean replay')
    actual = replies[0]['trace'][:reference['legal']]
    captured = [(r['inputs'], output['after'], output['before'])
                for r, output in zip(rows[:reference['legal']], actual, strict=True)]
    require(channels(captured, ids=2, depth=2) == reference['bus'], 'five-channel replay')
    result = {}
    for (name, *_), failed in zip(faults, replies[1:-1:2], strict=True):
        require(not failed['ok'], name)
        diag = failed['diagnostic']
        require(diag['code'] == 'E_MISMATCH', diag)
        event = diag['event']
        compare(failed['trace'], expected[:event['index']-1])
        result[name] = {k: event[k] for k in ('index', 'phase', 'signal', 'actual', 'expected')}
    witnesses = {
        'read_order': (21, 'after', 'rd_word', 3, 5),
        'write_order': (19, 'after', 'bresp', 0, 2),
        'wrong_id': (7, 'after', 'bid', 1, 0),
        'cross_page': (504, 'before', 'wr', 0, 1),
        'wrong_mask': (61, 'after', 'rdata', 3723362376, 3723372970),
        'extra_write': (26, 'before', 'wr', 0, 1),
    }
    columns = ('index', 'phase', 'signal', 'expected', 'actual')
    for name, witness in witnesses.items():
        require(tuple(result[name][k] for k in columns) == witness, (name, result[name]))
    return result


def check(work, compiler, jit, simulate_only):
    rows, result = traffic()
    for name in ('store.xum', 'words.hex', 'short.jsonl'):
        copyfile(HERE/name, work/name)
    copytree(HERE/'lib', work/'lib')
    require(list(map(json.loads, (HERE/'short.jsonl').read_text().splitlines())) == rows[:13],
            'stale example')
    (work/'vectors.jsonl').write_text(encode(rows))

    for engine, exe in [('interpreter', compiler), ('orc', jit)]:
        if exe is None:
            continue
        cmd = sandbox(exe, work)
        bad = run(work, [*cmd, 'store.xum', '--image', 'WORDS=words.hex'], '', 1, 'E_IMPORT')
        require(not bad, 'unbound output')
        act = run(work, [*cmd, *ARGS, '--sim', 'short.jsonl', '--engine', engine], '')
        compare(act, trace(rows[:13], 'sim', engine))
        result[engine] = dict(response_samples=response_faults(work, cmd, engine),
                              faults=mutations(work, cmd, engine, rows, result))
    if jit:
        require(result['interpreter'] == result['orc'], 'inconsistent diagnostics')
    if not simulate_only:
        points = []
        for row in rows:
            for high, key in enumerate(('before', 'expect')):
                seen = row.get(key, {})
                points.append((dict(row['inputs'], clk=high),
                               {k: word(v, OUTS[k]) for k, v in seen.items()}))
        case = Case('store', 'store', (HERE/'store.xum').read_text(), INS, OUTS, {}, points, {})
        result['hardware'] = hardware(work, [compiler, *ARGS], case)
    return result


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('compiler', type=Path)
    cli.add_argument('--jit', type=Path, help='second program compiled with llvm-orc')
    cli.add_argument('--simulation-only', action='store_true', help='skip hardware replay')
    opt = cli.parse_args()
    with TemporaryDirectory() as path:
        print(json.dumps(check(Path(path), opt.compiler.resolve(),
                               opt.jit.resolve() if opt.jit else None,
                               opt.simulation_only), sort_keys=True))
