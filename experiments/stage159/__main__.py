"""Replay resident drafts and cross-process snapshot tokens on read-only inputs."""
import argparse
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from experiments.evidence import snapshot
from experiments.iteration.standalone import RUNTIME, isolated_run
from experiments.stage72 import require

ROOT = Path(__file__).resolve().parents[1]


def check(work, compiler, static, prior):
    source = work / 'source'
    data = ROOT / 'stage156'
    shutil.copytree(ROOT / 'stage124/ports', source)
    for name in ('adjustments.jsonl', 'activity.jsonl', 'wiring.json', 'review.json', 'add.xum'):
        shutil.copy(data / name, work / name)
    run = isolated_run(work, compiler, runtime=() if static else RUNTIME)
    cli = ['assist', 'source/xumi.toml', '--review', 'review.json', '--path', 'left']
    original = json.loads(run(*cli))
    options = dict(plan='review.json', path='left')
    query = dict(version=1, top='source/xumi.toml', review=options)
    ref = dict(options, baseline=original['snapshot'])
    leaf = '/project/source/sample_stage.xum'
    top = '/project/source/readout.xum'
    good = (data / 'add.xum').read_text()
    bad = (source / 'readout.xum').read_text().replace('din = first', 'din = second')
    edit = dict(query, review=ref, overlays={leaf: good})
    wrong = dict(edit, overlays={leaf: good, top: bad})
    invalid = dict(edit, overlays={leaf: 'module sample_stage('})
    extra = dict(edit, overlays={leaf: (data / 'duplicate.xum').read_text()})
    full = dict(edit, review=dict(ref, full=True))
    undo = dict(query, review=ref)

    def session(*requests):
        lines = ''.join(json.dumps(r) + '\n' for r in requests)
        result = run('--session-v1', data=lines.encode(), status=1)
        answers = [json.loads(row) for row in result.splitlines()]
        require(len(requests) == len(answers), 'missing session replies')
        return answers

    first, preview, swapped, syntax, redundant, fixed, end = session(
        query, edit, wrong, invalid, extra, full, undo)
    require(first['snapshot'] == original['snapshot'] == end['snapshot'] and
            first['review'] == original['review'] == end['review'], 'restore')
    require(not first['reuse']['compiler'] and end['reuse']['compiler'], end['reuse'])
    require(preview['ok'] and preview['review']['selection']['deferred'] == ['activity'] and
            preview['review']['tests']['adjustments']['checked'] == 3, 'selection')
    event = swapped['review']['tests']['adjustments']['diagnostic']['event']
    require(not swapped['ok'] and swapped['review']['wiring']['diagnostic']['code'] == 'E_WIRING'
            and (event['index'], event['phase'], event['signal'], event['expected'],
                 event['actual']) == (2, 'after', 'left', 0, 5), event)
    require(not syntax['ok'] and syntax['diagnostic']['code'] == 'E_SYNTAX', syntax)
    require(not redundant['ok'] and redundant['review']['budget']['violations'] == [
        dict(metric='register_bits', max=14, actual=28)], 'excess state')
    require(fixed['ok'] and fixed['review']['edit']['rebuilt'] == [] and
            fixed['review']['tests']['activity']['checked'] == 2, 'recovery')

    # CLI -> V1 -> CLI: neither process can use the other process's RAM.
    (work / 'snapshot.json').write_text(json.dumps(first))
    cold = json.loads(run(*cli, '--baseline', 'snapshot.json', '--replace',
                          'source/sample_stage.xum=add.xum', '--full'))
    for key in ('tests', 'selection', 'budget', 'wiring', 'diff', 'overlays'):
        require(cold['review'][key] == fixed['review'][key], key)
    if prior is not None:
        previous = isolated_run(work, prior)
        if previous('--version').startswith(b'xdl '):
            # A legacy project parser requires the original filenames and manifest.
            rev = "4a0af7b5f6075ace73341e8c80d73118ef82c5831ade7ab93eb071d4a25aed26"
            with snapshot(rev, 'experiments/stage124/ports', 'experiments/stage156') as root:
                old_work = root / 'experiments/stage156'
                (root / 'experiments/stage124/ports').rename(old_work / 'source')
                old = json.loads(isolated_run(old_work, prior)('assist', 'source/xdl.toml', *cli[2:]))
        else:
            old = json.loads(previous(*cli))
        require(old['compiler'] != first['compiler'], 'same compiler')
        stale = dict(edit, review=dict(ref, baseline=old['snapshot']))
        denied, recovered = session(stale, full)
        require(denied['diagnostic']['code'] == 'E_STALE' and recovered['ok'], denied)
    print(json.dumps(dict(checked=[3, 2], fault=event, stale_program=prior is not None,
                          recovered=fixed['reuse'], undo=end['review']['status'])))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('compiler', type=Path)
    parser.add_argument('--static-orc', action='store_true')
    parser.add_argument('--prior', type=Path, help='different ordinary xumi with CLI review')
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        check(Path(tmp), args.compiler.resolve(strict=True), args.static_orc,
              args.prior.resolve(strict=True) if args.prior else None)
