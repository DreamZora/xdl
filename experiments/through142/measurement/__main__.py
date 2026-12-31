"""Check one real migration against physical lane numbers and accepted captures."""
import argparse
import json
import random
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory

from experiments.iteration.standalone import RUNTIME, isolated_run
from experiments.stage78lang.replay import call, require, word
from experiments.stage91.widths.cost import run_xumi
from experiments.stage92.delay import Case
from experiments.stage92.delay.__main__ import hardware

HERE = Path(__file__).parent.resolve()
FORMATS = ['sv', 'v', 'rtlil', 'gates']


def vectors(version, width):
    rng = random.Random(142)
    scale = 1 << width
    limit = 4 * scale - 1
    active = [0, 3, 4] if version == 'before' else [0, 1, 4]
    result = None
    for cycle in range(257):
        lanes = [rng.randrange(scale) for _ in range(5)]
        bias = rng.randrange(limit + 1)
        tag, bypass = cycle % 8, (cycle // 2) % 2
        if cycle in (1, 2):
            lanes, bias = [scale - 1] * 5, limit
        pins = dict(rst=int(cycle % 71 == 0), capture=int(cycle % 5 != 4),
                    samples=sum(v << (width * i) for i, v in enumerate(lanes)),
                    control=(tag << (width + 3)) | (bias << 1) | bypass)
        row = dict(inputs=pins)
        if result is not None:
            row['before'] = result
        if pins['rst']:
            result = dict(tag=0, reading=0, clipped=0, alarm_tag=0)
        elif pins['capture']:
            total = sum(lanes[i] for i in active)
            if version == 'before' or not bypass:
                total += bias
            result = dict(tag=tag, reading=min(total, limit), clipped=int(total > limit),
                          alarm_tag=tag if total > limit else result["alarm_tag"])
        yield dict(row, expect=result)


def jsonl(rows):
    return ''.join(json.dumps(row, separators=(',', ':')) + '\n' for row in rows)


def physical(work, compiler, version, width, vectors):
    inputs = dict(clk=1, rst=1, capture=1, samples=5 * width, control=width + 6)
    outputs = dict(tag=3, reading=width + 2, clipped=1, alarm_tag=3)
    rows = []
    for row in vectors:
        for clk, key in enumerate(('before', 'expect')):
            expected = {k: word(row[key][k], w) if key in row else 'x' * w
                        for k, w in outputs.items()}
            rows.append((dict(clk=clk, **row['inputs']), expected))
    case = Case(version, 'meter', (work/'meter.xum').read_text(), inputs, outputs,
                dict(W=width), rows, {}, notice=width == 5)
    cmd = [compiler, 'meter.xum', '--lib', 'correct.xum', '--library-root', 'stdlib',
           '-P', f'W={width}']
    for fmt, mode in [('v', '-g2005'), ('sv', '-g2012')]:
        (work/'design').write_text(run_xumi(work, *cmd, '--emit', fmt, notice=case.notice))
        call(work, 'iverilog', mode, '-s', 'meter', '-tnull', 'design')
    return hardware(work, cmd, case)


def verify(compiler, library, static):
    costs = {}
    with TemporaryDirectory() as directory:
        work = Path(directory)
        copytree(library, work/'stdlib')
        versions = {}
        for stage in ('before', 'after'):
            copytree(HERE/stage, work/stage)
            versions[stage] = {f'/project/{p.name}': p.read_text()
                               for p in (work/stage).glob('*.xum')}
        run = isolated_run(work, compiler, runtime=() if static else RUNTIME)
        diff = json.loads(run('diff', 'before/meter.xum', 'after/meter.xum', '--json',
                              '--library-root', 'stdlib', '--old', '--lib', 'before/correct.xum',
                              '--new', '--lib', 'after/correct.xum'))
        require(any(c['path'] == 'meter.cal.bypass' for c in diff['changes']), diff)
        base = dict(version=1, top='meter.xum', libs=['correct.xum'], library_roots=['stdlib'],
                    emit=FORMATS, engine='orc' if static else 'interpreter')
        requests = []
        for stage, width in [('before', 4), ('after', 4), ('after', 5)]:
            filename = f'{stage}{width}.jsonl'
            frames = list(vectors(stage, width))
            if stage == 'after' and width == 4:
                require((HERE/'short.jsonl').read_text() == jsonl(frames[:6]), 'short trace drift')
            (work/filename).write_text(jsonl(frames))
            for path, text in versions[stage].items():
                (work/Path(path).name).write_text(text)
            costs[filename] = physical(work, compiler, stage, width, frames)
            requests.append(dict(base, params=dict(W=width), sim=filename, overlays=versions[stage]))
        for path, text in versions['before'].items():
            (work/Path(path).name).write_text(text)
        old, new, wide = requests
        bad = dict(new['overlays'])
        bad['/project/meter.xum'] = bad['/project/meter.xum'].replace('capture, update,', 'capture, cfg,')
        wrong = dict(new['overlays'])
        wrong['/project/correct.xum'] = wrong['/project/correct.xum'].replace('bypass ? 0 : bias', 'bias')
        sequence = [old, new, dict(new, overlays=bad), new, wide, dict(new, overlays=wrong), new, old]
        replies = list(map(json.loads, run('--session-v1', data=jsonl(sequence).encode(), status=1).splitlines()))
        for i, (reply, req) in enumerate(zip(replies, sequence, strict=True)):
            if i in (2, 5):
                require(not reply['ok'] and 'artifacts' not in reply, reply.keys())
                diag = reply['diagnostic']
                if i == 2:
                    require(diag['code'] == 'E_TYPE' and diag['instance'] == 'meter' and
                            'Reading' in diag['message'] and 'Header' in diag['message'], diag)
                    where = diag['primary']
                    line = bad['/project/meter.xum'].splitlines()[where['line'] - 1]
                    require(line[where['column'] - 1:where['end_column'] - 1] == 'cfg', where)
                else:
                    event = diag['event']
                    require(diag['code'] == 'E_MISMATCH' and len(reply['trace']) == 2 and
                            (event['index'], event['phase'], event['signal'], event['expected'],
                             event['actual']) == (3, 'after', 'reading', 45, 63), diag)
                print(i, diag['code'], diag['message'])
                continue
            cold = json.loads(run('--session-v1', data=jsonl([req]).encode()))
            require(reply['ok'] and reply['artifacts'] == cold['artifacts'] and
                    reply['trace'] == cold['trace'], (i, reply.get('diagnostic')))
            summary = reply['trace'][-1]
            require(summary['engine'] == base['engine'] and summary['samples'] == summary['checked'] == 257, summary)
            if i in (1, 7):
                require(set(reply['rebuilt']) == {'meter', 'correct$W$4'} and
                        len(reply['reused']) == 2, reply['rebuilt'])
            if i == 3:
                require(not reply['rebuilt'] and reply['plan_reused'], reply['rebuilt'])
            if i == 4:
                require(len(reply['rebuilt']) == 4 and not reply['reused'], reply['rebuilt'])
                require([n['code'] for n in reply['notices']] == ['N_UNVERIFIED_PARAMS'], i)
            print(i, reply['rebuilt'], reply['reused'])
        return costs


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('compiler', type=Path)
    parser.add_argument('--library', type=Path, default=Path('stdlib'))
    parser.add_argument('--static-orc', action='store_true')
    args = parser.parse_args()
    print(json.dumps(verify(args.compiler.resolve(), args.library, args.static_orc), sort_keys=True))
