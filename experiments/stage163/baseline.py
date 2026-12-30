"""Check the archived mutant matrix independently of xdl mutants."""
import argparse
import csv
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from experiments.stage96.runner import equal
from experiments.stage107.__main__ import write_rows
from experiments.stage156hold.checks import place
from experiments.stage156hold.oracle import HERE, TASKS, rows, sources
from experiments.stage156hold.review import final

GUARD = HERE.parents[1] / 'docs/measurements/ai-edits/guard'


def prepare(task, work):
    with (GUARD/'matrix.csv').open() as f:
        expected = {r['case']: r for r in csv.DictReader(f)
                    if r['task'] == task and r['scope'] == 'inside'}
    cases = {}
    for line in (GUARD/'mutations.jsonl').read_text().splitlines():
        change = json.loads(line)
        if change.pop('task') == task:
            name = change.pop('case')
            if name in expected:
                cases[name] = change
    equal(set(cases), set(expected) - {'correct'}, task)
    place(work, task, final(task, 'review'))
    for name in ('wiring.json', 'public.jsonl'):
        shutil.copyfile(HERE/task/name, work/name)
    shutil.copyfile(GUARD/task/'directed.jsonl', work/'directed.jsonl')
    for width in TASKS[task][1]:
        write_rows(work, rows(task, width), f'hidden{width}.jsonl')
    return expected, cases


def design(task, folder=Path('.')):
    top, *libs = sources(task)
    return [str(folder/top), *(arg for name in libs for arg in ('--lib', str(folder/name)))]


def check(compiler, task, work):
    expected, cases = prepare(task, work)
    counts = dict.fromkeys(('public', 'standalone', 'all_original', 'directed_full', 'multi'), 0)
    cmd = design(task)
    before = design(task, Path('original'))
    (work/'original').mkdir()
    place(work/'original', task, work)
    for name, row in expected.items():
        place(work, task, work/'original')
        if name != 'correct':
            path = work/cases[name]['file']
            text = path.read_text()
            for old, new in cases[name]['changes']:
                equal(text.count(old), 1, (task, name, old))
                text = text.replace(old, new)
            path.write_text(text)

        def run(*args, code=0):
            proc = subprocess.run([compiler, *args], cwd=work, capture_output=True,
                                  text=True, timeout=30)
            equal(proc.returncode, code, (task, name, args, proc.stderr[:200]))
            return proc

        trials = {'public': [], 'directed': []}
        trials.update({f'hidden{w}': ['-P', f'W={w}'] for w in TASKS[task][1]})
        for test, params in trials.items():
            sample = int(row[test])
            result = run(*cmd, *params, '--sim', test+'.jsonl', code=int(bool(sample)))
            if sample:
                equal(f'E_MISMATCH: sample {sample} ' in result.stderr, True, result.stderr)
            else:
                equal(json.loads(result.stdout.splitlines()[-1])['checked'],
                      257 if params else 6, (name, test))
        wiring = run('wiring', 'check', 'wiring.json', *cmd, code=int(row['wiring']))
        if wiring.returncode:
            equal('E_WIRING' in wiring.stderr, True, wiring.stderr)
        diff = run('diff', before[0], cmd[0], '--json', '--old', *before[1:], '--new', *cmd[1:])
        bits = json.loads(diff.stdout)['new']['metrics']['register_bits']
        equal(bits, int(row['bits']), name)
        if name != 'correct':
            for mode in counts:
                counts[mode] += int(row[mode]) != 0
    return counts


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('compiler', type=Path)
    totals = []
    exe = parser.parse_args().compiler.resolve(strict=True)
    for task in TASKS:
        with TemporaryDirectory() as tmp:
            totals.append(check(exe, task, Path(tmp)))
    counts = {k: sum(x[k] for x in totals) for k in totals[0]}
    equal(list(counts.values()), [6, 8, 11, 11, 12], 'detections out of twelve')
    print(json.dumps(counts))
