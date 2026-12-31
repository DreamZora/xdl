"""A clean compiler and one persistent V1 process per edit sequence."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from ...conv.edits.session import memory_kib, session
from ...interconnect.edits import normalized
from ...stage7a.runner import invoke, success
from ...stage7d.check_session import request
from ...stage7d.long_session import CACHE, apply, encode
from .workspace import package

TARGETS = ['sv', 'v', 'rtlil', 'gates']
ALL = ['ir', 'signature', 'timing', 'map', 'netmap', *TARGETS]


def inputs(step, emit):
    vectors = ''.join(encode(row) + '\n' for row in step['rows'])
    files = step['files'] | {'run.jsonl': vectors}
    msg = dict(version=1, top=step['top'], params=step['params'], sim='run.jsonl',
               libs=sorted(step['files'].keys() - {step['top']}), emit=emit)
    return files, msg


def check_trace(step, reply):
    status, rows = step.get('error'), step['rows']
    outputs = set() if status else set(step['emit'])
    if reply['ok'] is not (status is None) or set(reply.get('artifacts', {})) != outputs:
        raise ValueError(f"{step['name']}: {reply.get('diagnostic')}")
    expected = [dict(sample=i, before=r.get('before'), after=r['expect'])
                for i, r in enumerate(rows, 1)]
    if not status:
        expected.append(dict(status='ok', engine='interpreter', checked=len(rows), samples=len(rows)))
    else:
        d = reply['diagnostic']
        if d['code'] != status or d['primary']['file'] not in step['files']:
            raise ValueError(f"unexpected error {d}")
        if status == 'E_MISMATCH':
            e = step['event']
            line = e['index']
            event = dict(e, kind='sample', inputs=rows[line - 1]['inputs'])
            if d['event'] != event or (d['secondary']['file'], d['secondary']['line']) != ('run.jsonl', line):
                raise ValueError(f"wrong first mismatch {d}")
            expected = expected[:line - 1]
        else:
            if 'trace' in reply or d['primary']['file'] != step['primary']:
                raise ValueError(f"unexpected location or stale result {d}")
            return
    if encode(reply['trace']) != encode(expected):
        raise ValueError(f"{step['name']}: stale or incomplete samples")


def inventory(step, art):
    ir, mapping, netmap = (art[name] for name in ['ir', 'map', 'netmap'])
    defs = ir['definitions']
    paths = {}
    stack = [(ir['top'], ir['top'])]
    registers = storage = 0
    while stack:
        path, key = stack.pop()
        node = defs[key]
        paths[path] = key
        registers += sum(s['width'] for s in node['signals'].values() if s['role'] == 'register')
        storage += sum(m['width'] * m['depth'] for m in node.get('memories', {}).values())
        stack.extend((f'{path}.{instance}', child['definition'])
                     for instance, child in node.get('instances', {}).items())
    for index in [mapping, netmap]:
        if (len(paths) != step['children'] + 1 or paths != index['paths']
                or defs.keys() != index['definitions'].keys()
                or index['sources'].keys() != step['files'].keys()):
            raise ValueError(f"{step['name']}: stale path, unit or source")
    if mapping['sources'] != netmap['sources'] or ir['top'] != Path(step['top']).stem:
        raise ValueError(f"{step['name']}: inconsistent source maps")
    return dict(children=len(paths) - 1, files=len(step['files']), definitions=len(defs),
                register_bits=registers, memory_bits=storage,
                bytes={key: len(art[key].encode()) for key in TARGETS})


def verify(work, compiler, msg, art, stale):
    cmd = [compiler, msg['top']]
    for lib in msg['libs']:
        cmd.extend(['--lib', lib])
    for key, value in msg['params'].items():
        cmd.extend(['-P', f'{key}={value}'])
    args = ['--verify-map', 'netmap']
    if stale:
        old = invoke(work, cmd, *args)
        if old.returncode != 1 or old.stdout or 'E_STALE_MAP' not in old.stderr:
            raise ValueError(f'stale mapping not rejected: {old.stderr}')
    (work / 'netmap').write_text(encode(art['netmap']))
    for key in TARGETS:
        (work / key).write_text(art[key])
        args.extend([f'--verify-{key}', key])
    result = json.loads(success(invoke(work, cmd, *args)))
    if result != dict(ok=True, top=art['ir']['top'], verified=['map', *sorted(TARGETS)]):
        raise ValueError('incomplete map verification')


def invalidation(ir, previous, step):
    """Cones from IR edges and edited files, independent of V1 cache counters."""
    defs = ir['definitions']
    if not previous:
        return sorted(defs)
    changed = {key for key, unit in defs.items()
               if previous['files'][unit['source']] != step['files'][unit['source']]}
    if 'rebuilt' in step:
        declared = {key for key, unit in defs.items() if unit['module'] in step['rebuilt']}
        if not changed <= declared:
            raise ValueError('declared rebuild skips an edited definition')
        changed.update(declared)
    if previous['params'] != step['params']:
        changed.add(ir['top'])
    while True:
        also = {key for key, unit in defs.items()
                if any(child['definition'] in changed for child in unit.get('instances', {}).values())}
        if also <= changed:
            return sorted(changed)
        changed |= also


def check_reuse(reply, expected, all_units):
    if (sorted(reply['rebuilt']) != expected
            or sorted(reply['reused']) != sorted(set(all_units) - set(expected))
            or reply['timing_rebound'] is not bool(expected)
            or reply['plan_reused'] is not (not expected)):
        raise ValueError(f"expected {expected}, got {[(k, reply[k]) for k in CACHE]}")


def pair(compiler, dirs, warm, previous, files, msg, fault, first):
    replies, measures = {}, {}
    for mode in (first, 'cold' if first == 'warm' else 'warm'):
        folder = dirs[mode]
        start = perf_counter_ns()
        apply(folder, previous, files)
        if mode == 'cold':
            with session(folder, compiler, errors=fault) as proc:
                replies[mode] = request(proc, msg)
                elapsed = perf_counter_ns() - start
                memory = memory_kib(proc)
        else:
            replies[mode] = request(warm, msg)
            elapsed = perf_counter_ns() - start
            memory = memory_kib(warm)
        measures[mode] = [elapsed, memory['rss'], memory['peak']]
    if normalized(replies['cold']) != normalized(replies['warm']):
        raise ValueError(f"{msg['top']}: cold/warm disagreement")
    return replies, measures


def experiment(compiler, cases, emit, rounds, reference=None):
    jobs = [(dict(s, emit=emit), *inputs(s, emit)) for s in cases]
    report = {}
    for i in range(rounds):
        with TemporaryDirectory() as tmp:
            dirs = {k: Path(tmp) / k for k in ('warm', 'cold')}
            for root in dirs.values():
                root.mkdir()
            with session(dirs['warm'], compiler, errors=True) as warm:
                previous, built, mapped, pinned = {}, None, None, None
                for j, (step, files, msg) in enumerate(jobs):
                    name = step['name']
                    first = 'warm' if (i + j) % 2 else 'cold'
                    replies, samples = pair(compiler, dirs, warm, previous, files, msg,
                                            'error' in step, first)
                    previous = files
                    reply = replies['warm']
                    check_trace(step, reply)
                    if j == 0:
                        base = normalized(reply)
                    elif name == 'restore' and base != normalized(reply):
                        raise ValueError('rollback did not restore the starting response')
                    outcome = dict(outcome=step.get('error', 'ok'), samples=len(reply.get('trace', [])))
                    if reply['ok']:
                        art = reply['artifacts']
                        if emit:
                            units = sorted(art['ir']['definitions'])
                            rebuilt = invalidation(art['ir'], built, step)
                            outcome.update(inventory(step, art))
                            if not i:
                                stale = bool(mapped and (mapped['files'] != step['files']
                                                         or mapped['params'] != step['params']))
                                verify(dirs['warm'], compiler, msg, art, stale)
                                mapped = step
                        else:
                            rebuilt = reference[name]['rebuilt']
                            units = sorted(rebuilt + reference[name]['reused'])
                        check_reuse(replies['cold'], units, units)
                        check_reuse(reply, rebuilt, units)
                        outcome.update(rebuilt=rebuilt, reused=sorted(reply['reused']),
                                       plan_reused=reply['plan_reused'], samples=len(step['rows']))
                    else:
                        outcome.update(diagnostic=reply['diagnostic'])
                    # An E_MISMATCH follows successful elaboration; E_NAME does not.
                    if step.get('error') in (None, 'E_MISMATCH'):
                        built = step
                    if emit and not i:
                        outcome['lock'] = package(Path(tmp), dirs, step, reply, compiler)
                        changes = sorted(path for path, text in step['files'].items()
                                         if path != step['top'] and (not pinned or pinned[path] != text))
                        if pinned and outcome['lock']['changed'] != changes:
                            raise ValueError(f'{name}: lock does not track edited dependency')
                        if reply['ok']:
                            pinned = step['files']
                        current = (dirs['warm'] / 'xumi.lock').read_bytes()
                        if not j:
                            original = current
                        elif name == 'restore' and original != current:
                            raise ValueError('dependency lock changed after rollback')
                    if i == 0:
                        report[name] = dict(outcome, cold=[], warm=[])
                    else:
                        for key, value in outcome.items():
                            if value != report[name][key]:
                                raise ValueError(f'round {i} {name}: unstable {key}')
                    for mode, values in samples.items():
                        report[name][mode].append(values)
    return report
