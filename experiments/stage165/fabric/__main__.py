"""Recheck all three switchboard starts and reference edits on a supplied compiler."""
import argparse
import json
from pathlib import Path
from shutil import copy
import subprocess
from tempfile import TemporaryDirectory

from .oracle import HERE, SOURCES, call, evaluate, require, score
from .traffic import model
from .challenge import counterexample


def review(work, exe, folder):
    for name in ('review.json', 'wiring.json', 'public.jsonl'):
        copy(folder/name, work)
    task = folder.name
    rows, _ = model(task, 8, 5, public=True)
    public = [json.loads(line) for line in (work/'public.jsonl').read_text().splitlines()]
    require(rows == public, ('stale public sample', task))
    spec = json.loads((folder/'case.json').read_text())
    cmd = [exe, 'assist', *SOURCES, '--review', 'review.json', '--path', spec['path']]
    (work/'base.json').write_text(call(work, cmd))
    changes = ['--baseline', 'base.json', '--full']
    for name in spec['edit']:
        copy(work/name, work/('ref-'+name))
        changes.extend(['--replace', name+'=ref-'+name])
    raw = subprocess.run([*cmd, *changes], cwd=work, text=True, capture_output=True, timeout=60)
    require(raw.returncode == 1, ('initial design must not meet target', task, raw.stderr))
    start = json.loads(raw.stdout)['review']
    if task == 'refactor':
        require(start['tests']['traffic']['status'] == 'passed', 'equivalent starting point')
        require(start['budget']['violations'] == [dict(actual=57, metric='register_bits', max=54)],
                start['budget'])
        initial = start['budget']['violations'][0]
    else:
        event = start['tests']['traffic']['diagnostic']['event']
        initial = {k: event[k] for k in ('index', 'phase', 'signal', 'expected', 'actual')}
        expected = [2, 'before', 'accepted', 2, 1] if task == 'feature' else [5, 'after', 'count_a', 3, 2]
        require(list(initial.values()) == expected, initial)
    for path in (folder/'solution').glob('*.xum'):
        require(path.name in spec['edit'], ('out of scope', path.name))
        copy(path, work/('ref-'+path.name))
    for test in ('solution', 'mutant'):
        if test == 'mutant':
            fault = counterexample(work, exe, task)
        reviewed = json.loads(call(work, [*cmd, *changes]))['review']
        require(reviewed['status'] == 'checked' and reviewed['wiring']['status'] == 'matched'
                and reviewed['tests']['traffic']['checked'] == len(rows), (test, reviewed['status']))
    return initial, fault


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('compiler', type=Path)
    parser.add_argument('--hardware', action='store_true')
    parser.add_argument('--orc', action='store_true')
    args = parser.parse_args()
    exe = args.compiler.resolve()
    options = dict(hardware=args.hardware, orc=args.orc)
    results = {}
    for task in ('feature', 'fix', 'refactor'):
        folder = HERE/task
        with TemporaryDirectory() as directory:
            work = Path(directory)
            for src in [HERE/'project', folder/'start']:
                for path in src.glob('*.xum'):
                    copy(path, work)
            initial, fault = review(work, exe, folder)
            if task == 'refactor':
                original = results['feature']['start']  # Same exact files in both starts.
            else:
                original = evaluate(exe, task, work, original=True, **options)
            for path in (folder/'solution').glob('*.xum'):
                copy(path, work)
            final = score(exe, task, work, **options)
            results[task] = dict(initial=initial, start=original, solution=final, mutation=fault)
    print(json.dumps(results, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
