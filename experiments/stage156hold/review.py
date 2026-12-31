"""Score command-level safeguards separately from the edits that agents submitted."""
import json
from pathlib import Path
from shutil import copytree
import subprocess
from tempfile import TemporaryDirectory

from experiments.holdout import submitted
from experiments.stage96.runner import equal, session
from experiments.stage107.__main__ import write_rows
from .oracle import HERE, TASKS, rows, sources

ANSWERS = HERE / 'answers'


def final(task, arm):
    path = submitted(ANSWERS)/task/arm
    return max(path.iterdir(), key=lambda p: int(p.name))


def command(exe, task, work, args, code):
    top, *libs = sources(task)
    cmd = [exe, 'assist', top]
    for file in libs:
        cmd.extend(['--lib', file])
    cmd.extend(['--review', 'review.json', '--path', 'wire_a' if task == 'hub' else 'yr'])
    p = subprocess.run([*cmd, *args], cwd=work, timeout=60, capture_output=True, text=True)
    equal(p.returncode, code, (cmd, args, p.stderr[:256], p.stdout[:500]))
    return json.loads(p.stdout)


def check(exe, task, work):
    originals = {p.name: p.read_bytes() for p in work.iterdir()}
    base = command(exe, task, work, [], 0)
    (work/'base.json').write_text(json.dumps(base))
    report = {}
    cmd = ['--baseline', 'base.json']
    updated = {p.name: p.read_text() for p in final(task, 'review').glob('*.xum')}

    def preview(name, changes, code, full=False):
        args = cmd.copy()
        for source, text in changes.items():
            file = 'draft-' + source
            (work/file).write_text(text)
            args.extend(['--replace', source+'='+file])
        data = command(exe, task, work, [*args, '--full'] if full else args, code)
        # Neither rejection nor success writes any source, test or plan.
        for original, value in originals.items():
            equal((work/original).read_bytes() == value, True, original)
        review = data['review']
        equal(review['status'], 'checked' if code == 0 else 'rejected', name)
        if name in ('unlisted_flag', 'unlisted_flag_all'):
            equal(review['wiring']['unchecked_changes'], ['hub.tx_b.tail'], name)
        first = {}
        for test, result in review['tests'].items():
            if result['status'] == 'passed':
                equal(result['checked'], 6, test)
            else:
                event = result['diagnostic']['event']
                first[test] = [event[key] for key in ('index', 'signal', 'expected', 'actual')]
        summary = dict(selection=review['selection'], first=first, wiring=review['wiring']['status'],
                       violations=review['budget']['violations'])
        report[name] = summary
        return summary

    def pair(name, changes, code):
        local = preview(name, changes, code)
        full = preview(name+'_all', changes, code, full=True)
        equal(full['selection']['deferred'], [], name)
        for key in ('wiring', 'violations'):
            equal(local[key], full[key], name)
        for selected in local['selection']['selected']:
            equal(local['first'].get(selected), full['first'].get(selected), name)
        return local

    original = 'bypass.xum' if task == 'hub' else 'sample_delay.xum'
    src = originals[original].decode()
    (work/original).write_text(src + '// source changed after the snapshot\n')
    (work/'old.xum').write_text(src)
    stale = command(exe, task, work, [*cmd, '--replace', original+'=old.xum'], 2)
    equal(stale['diagnostic']['code'], 'E_STALE', task)
    report['stale'] = stale['diagnostic']['code']
    (work/original).write_text(src)

    if task == 'hub':
        crossed = originals['hub.xum'].decode().replace("data = data_a", "data = data_b")
        bad = pair('swapped', {**updated, 'hub.xum': crossed}, 1)
        equal((bad['wiring'], bad['first']), ('failed', {}), task)
        # The public data coincide. Hidden input bytes separate the two origins.
        write_rows(work, rows(task, 5), 'reserved.jsonl')

        def hidden(change, expected):
            overlays = {str(work/p): v for p, v in {**updated, 'hub.xum': change}.items()}
            req = dict(version=1, top="hub.xum", libs=sources(task)[1:],
                       sim="reserved.jsonl", overlays=overlays)
            mismatch, = session(work, exe, [req])
            fault = mismatch['diagnostic']['event']
            obs = [fault[key] for key in ('index', 'signal', 'expected', 'actual')]
            equal(obs, expected, task)
            return obs

        report['reserved_swap'] = hidden(crossed, [2, 'wire_a', 2, 0])
        # The frozen wiring contract covered data, not the two low-activity
        # flags. Test what full-plan acceptance actually guarantees.
        flag = originals['hub.xum'].decode().replace("tail = tail_b", "tail = mark_b")
        pair('unlisted_flag', {**updated, 'hub.xum': flag}, 0)
        report['reserved_flag'] = hidden(flag, [10, 'wire_b', 82, 83])
        expanded = json.loads(originals['wiring.json'])
        expanded['checks']['hub.tx_b.tail'] = ['input', 1, 'tail_b']
        (work/'wiring.json').write_text(json.dumps(expanded))
        (work/'base.json').write_text(json.dumps(command(exe, task, work, [], 0)))
        (work/'flag.xum').write_text(flag)
        flags = [*cmd, '--replace', 'hub.xum=flag.xum']
        for source in updated:
            flags.extend(['--replace', source+'=draft-'+source])
        observed = command(exe, task, work, flags, 1)
        equal(observed['review']['wiring']['status'], 'failed', task)
        report['extended_contract'] = observed['review']['wiring']['diagnostic']['code']
        equal(report['extended_contract'], 'E_WIRING', task)
        (work/'wiring.json').write_bytes(originals['wiring.json'])
        (work/'base.json').write_text(json.dumps(base))
        cut = pair('one_sided', {'frame.xum': updated['frame.xum']}, 1)
        equal(cut['first']['decoded'], [2, 'left', 2, 1], task)
        fault = src.replace("a ^ b", "a | b")
        peer = pair('wrong_live', {**updated, original: fault}, 1)
        equal(peer['first']['bypass'], [1, 'live', 0, 1], task)
    else:
        duplicate = src.replace('        next held', '        reg duplicate: uint[W] = 0\n'
                                '        next duplicate = flush ? 0 : (en ? d : duplicate)\n'
                                '        next held').replace('drive q = held', 'drive q = held | duplicate')
        bad = pair('oversize', {**updated, original: duplicate}, 1)
        equal((bad['wiring'], bad['first']), ('matched', {}), task)
        equal(bad['violations'], [dict(actual=21, max=17, metric='register_bits')], task)
        peer = updated['press.xum'].replace('en = ed', 'en = er')
        broken = pair('wrong_enable', {**updated, 'press.xum': peer}, 1)
        equal(broken['first']['peers'], [3, 'yd', 4, 2], task)
    success = pair('restored', updated, 0)
    equal(success['selection']['deferred'], ['bypass'] if task == 'hub' else [], task)
    return report


def safeguards(exe):
    with TemporaryDirectory() as root:
        return {task: check(exe, task, copytree(HERE/task, Path(root)/task)) for task in TASKS}
