"""Check assisted previews on a read-only project without a repository or Python."""
import argparse
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from experiments.iteration.standalone import RUNTIME, isolated_run
from experiments.stage72 import require

HERE = Path(__file__).resolve().parent


def check(compiler, static):
    with TemporaryDirectory() as temp:
        work = Path(temp)
        source = work/'source'
        shutil.copytree(HERE.parent/'stage124'/'ports', source)
        plans = work/'plans'
        plans.mkdir()
        for name in ('review.json', 'wiring.json', 'adjustments.jsonl', 'activity.jsonl'):
            shutil.copy(HERE/name, plans/name)
        for name in ('add.xum', 'duplicate.xum'):
            shutil.copy(HERE/name, work/name)
        top = source/'readout.xum'
        text = top.read_text()
        (work/'swapped.xum').write_text(text.replace('din = first', 'din = second'))
        run = isolated_run(work, compiler, runtime=() if static else RUNTIME)
        args = ['assist', 'source/xumi.toml', '--review', 'plans/review.json', '--path', 'left']
        base = run(*args)
        (work/'base.json').write_bytes(base)
        context = json.loads(base)['review']['context']
        files = {line['file'] for line in context['lines']}
        require(files == {'/project/source/readout.xum', '/project/source/sample_stage.xum'},
                files)
        size = sum(len(line['text'].encode()) for line in context['lines'])
        require(size == context['source_bytes'], context)

        def review(draft, *extra, status=0):
            result = run(*args, '--baseline', 'base.json', '--replace',
                         'source/sample_stage.xum=' + draft, *extra, status=status)
            data = json.loads(result)
            if status == 2:
                require(data['diagnostic']['code'] == 'E_STALE', data)
                return
            report = data['review']
            require(report['draft'] == ('preview' if status == 0 else 'discarded'), report)
            return report

        local = review('add.xum', '--limit', '1')
        require(local['context']['truncated'] and local['impacted_outputs'] == ['left', 'right']
                and local['selection']['selected'] == ['adjustments']
                and local['selection']['deferred'] == ['activity'], local)
        bad = review('add.xum', '--replace', 'source/readout.xum=swapped.xum', '--full', status=1)
        first = bad['tests']['adjustments']['diagnostic']['event']
        require(bad['wiring']['diagnostic']['code'] == 'E_WIRING' and
                (first['index'], first['signal'], first['expected'], first['actual'])
                == (2, 'left', 0, 5), bad)
        expensive = review('duplicate.xum', '--full', status=1)
        require(expensive['budget']['violations'] == [
            dict(metric='register_bits', max=14, actual=28)
        ] and all(t['status'] == 'passed' for t in expensive['tests'].values()), expensive)
        for file in (top, plans/'activity.jsonl', plans/'wiring.json', plans/'review.json'):
            old = file.read_bytes()
            file.write_bytes(old + b'\n')
            review('add.xum', status=2)
            file.write_bytes(old)
        good = review('add.xum', '--full')
        require(good['selection']['deferred'] == []
                and good['tests']['adjustments'] == local['tests']['adjustments']
                and good['tests']['activity']['checked'] == 2
                and good['budget']['violations'] == [] and run(*args) == base, good)
        print(json.dumps(dict(source_bytes=size, lines=len(context['lines']),
                              selected=local['selection'], wrong=first,
                              excess=expensive['budget']['violations'], stale=4,
                              restored=good['status']), sort_keys=True))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('compiler', type=Path)
    parser.add_argument('--static-orc', action='store_true')
    args = parser.parse_args()
    check(args.compiler.resolve(strict=True), args.static_orc)
