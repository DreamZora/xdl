"""Exercise explicit ownership, cache isolation and engine selection from real callers."""
import json
from hashlib import sha256
from pathlib import Path
from shutil import copyfile, copytree
import subprocess

from xdl_tools.coverage import require
from xdl_tools.project import build, digest, ProjectError
from ...stage76 import inventory
from . import BASE, HERE, ROOT, MEMBERS, POINTS, WIDE, expected, mutate, rows

EMIT = ['signature', 'ir', 'sv', 'v', 'rtlil', 'gates', 'netmap']
FIXTURE = ROOT / 'experiments/patchkit/examples/std'
LIBRARY = HERE.parent / 'candidate'
FROZEN = '9f303f4dceeea6708ce8f74a0f3ecb0e37155fffada9639334aeaa9d38876f74'
MASK = 'std/XMaskMerge.xdl'
OPTIMIZED = HERE.parent / 'mask/optimization' / MASK
DELAY = 'std/XDelay.xdl'
BOUNDED = HERE.parent / 'delay/optimization' / DELAY
BOUNDARIES = ((65, 3, 1), (66, 3, 1), (67, 3, 1))  # Mask widths 63, 64 and 65.
STATE_LIMIT = ((65, 3, 2), (66, 3, 2))  # 128 and 130 stored bits.


def equal(a, b, label):
    if a != b:
        raise ValueError(f"{label}: {str(a)[:240]} != {str(b)[:240]}")


def fingerprint(obj):
    return sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()


def snapshot(work, revision, prefix):
    def git(*args):
        return subprocess.check_output(['git', *args], cwd=ROOT)
    for path in git('ls-tree', '-r', '--name-only', revision, prefix).decode().splitlines():
        if path.endswith('.xdl'):
            dest = work / Path(path).relative_to(prefix)
            dest.parent.mkdir(exist_ok=True, parents=True)
            dest.write_bytes(git('show', f'{revision}:{path}'))


def fixture(work):
    work.mkdir()
    for name in ('LimitStage.xdl', 'short.jsonl'):
        copyfile(FIXTURE / name, work / name)
    (work / 'xdl.toml').write_text('version=1\ntop="LimitStage"\nsource="LimitStage.xdl"\n'
                                   'library_roots=["stdlib"]\n[tests]\nsuite="short.jsonl"\n')


def v1(work, exe, jobs, failures=False):
    result = subprocess.run([exe, '--session-v1'], cwd=work, capture_output=True,
                            input=''.join(json.dumps(j) + '\n' for j in jobs),
                            text=True, timeout=60)
    equal((result.returncode, result.stderr), (int(failures), ''), 'V1 status')
    out = [json.loads(s) for s in result.stdout.splitlines()]
    equal(len(out), len(jobs), 'V1 count')
    return out


def lock_upgrade(work, exe, base, candidate):
    """Change only the imported root contents while retaining paths and program."""
    app, cache = work / 'caller', work / 'cache'
    fixture(app)
    manifest, lock = app / 'xdl.toml', app / 'xdl.lock'
    before, after = base / 'std', candidate / 'std'
    old = sorted(p.name for p in before.glob('*.xdl'))
    for name in old:
        if name != 'numeric.xdl':
            equal(digest(before / name), digest(after / name), name)

    def accepted(create):
        first = build(manifest, exe, cache=cache, write_lock=create, locked=not create)
        hot = build(manifest, exe, cache=cache, locked=True)
        cold = build(manifest, exe, locked=True)
        unit = cold.report['units']['@root']
        for result, state in [(first, 'rebuilt' if create else 'reused'), (hot, 'reused')]:
            equal(result.artifacts, cold.artifacts, 'locked artifacts')
            equal(result.report['units']['@root'], dict(unit, state=state), 'locked cache')
        equal(unit['traces']['suite']['checked'], 10, 'old checks')
        require('notices' not in unit, 'legacy defaults became noisy')
        imports = json.loads(lock.read_bytes())['imports']
        for ref, meta in imports.items():
            equal(meta['sha256'], digest(app / ref), 'pinned import')
        req = dict(version=1, top='LimitStage.xdl', library_roots=['stdlib'],
                   emit=EMIT, sim='short.jsonl')
        reply, = v1(app, exe, [req])
        independent = [json.loads(s) for s in (app / 'short.jsonl').read_text().splitlines()]
        equal(reply['trace'], expected(independent, 'interpreter'), 'old trace')
        definitions = sorted(reply['artifacts']['ir']['definitions'])
        equal(len(definitions), 4, 'legacy reachable definitions')
        require(not any(m in key for key in definitions for m in MEMBERS.values()), 'unused instance')
        sources = reply['artifacts']['netmap'].pop('sources')
        equal(sources, {s: digest(app / s) for s in ('LimitStage.xdl', *imports)}, 'netmap inputs')
        return dict(lock=digest(lock), key=unit['key'], imports=sorted(imports),
                    trace=fingerprint(reply['trace']), definitions=definitions,
                    outputs={k: fingerprint(val) for k, val in reply['artifacts'].items()})

    def reject():
        prior = inventory(app), inventory(cache)
        for strict in (False, True):
            for directory in (None, cache):
                try:
                    build(manifest, exe, cache=directory, locked=strict)
                except ProjectError as e:
                    equal(e.code, 'E_LOCK', 'old lock')
                else:
                    raise ValueError('stale lock passed')
                equal((inventory(app), inventory(cache)), prior, 'stale lock side effects')

    copytree(base, app / 'stdlib')
    initial = accepted(True)
    saved = lock.read_bytes()
    (app / 'stdlib').rename(work / 'saved')
    copytree(candidate, app / 'stdlib')
    reject()
    upgrade = accepted(True)
    for k in ('trace', 'definitions', 'outputs'):
        equal(upgrade[k], initial[k], k)
    for k in ('key', 'lock'):
        require(upgrade[k] != initial[k], f'stale {k}')
    equal(sorted(set(upgrade['imports']) - set(initial['imports'])),
          ['stdlib/std/XRoundEven.xdl'], 'new reachable import')
    (app / 'stdlib').rename(work / 'enlarged')
    (work / 'saved').rename(app / 'stdlib')
    reject()
    lock.write_bytes(saved)
    equal(accepted(False), initial, 'rollback')
    return dict(before=initial, after=upgrade, stale_rejections=8, rollback=True)


def manifest(root):
    return {str(p.relative_to(root)): digest(p) for p in root.rglob('*.xdl')}


def checkout(work, library):
    base, candidate = work / 'old', work / 'candidate'
    snapshot(base, BASE, 'stdlib')
    snapshot(candidate, FROZEN, 'experiments/stage92/candidate')
    equal(manifest(candidate), manifest(library), 'candidate contents')
    return base, candidate


def adopted(work, actual, mask_only=False):
    """Use the actual library under a stable alias for path-bearing artifacts."""
    base, frozen = work / 'old', work / 'frozen'
    snapshot(base, BASE, 'stdlib')
    snapshot(frozen, FROZEN, 'experiments/stage92/candidate')
    accepted = manifest(frozen)
    changes = {MASK: OPTIMIZED} if mask_only else {MASK: OPTIMIZED, DELAY: BOUNDED}
    for member, file in changes.items():
        require(accepted[member] != digest(file), f'unchanged {member} implementation')
        accepted[member] = digest(file)
    current = manifest(actual)
    equal(sorted(current), sorted(accepted), 'adopted XDL members')
    for path in accepted:
        equal(current[path], accepted[path], f'adopted source {path}')
    alias = work / 'candidate'
    alias.symlink_to(actual.resolve(), target_is_directory=True)
    return base, alias, accepted


def prepare(work):
    src = (HERE / 'Blend.xdl').read_text()
    (work / 'Blend.xdl').write_text(src)
    plain = '\n'.join('' if l.startswith('import ') else l for l in src.splitlines()) + '\n'
    for prefix in ('Numeric', 'Bits', 'Queues'):
        plain = plain.replace(prefix + '.', '')
    (work / 'Plain.xdl').write_text(plain)
    requests = {}
    for w, f, n in (*POINTS, *BOUNDARIES, *STATE_LIMIT, WIDE):
        name = f'{w}-{f}-{n}.jsonl'
        (work / name).write_text(''.join(json.dumps(s) + '\n' for s in rows(w, f, n)))
        requests[(w, f, n)] = dict(version=1, top='Blend.xdl', library_roots=['candidate'],
                                   params=dict(W=w, F=f, N=n), emit=EMIT, sim=name)
    return requests


def sources(work, exe, request, actual):
    """Probe the explicit absolute path independently of the stable alias."""
    direct, = v1(work, exe, [dict(request, library_roots=[str(actual)])])
    alias, = v1(work, exe, [request])
    paths = {str(actual / f'std/{name}.xdl') for name in (*MEMBERS, *MEMBERS.values(), 'XNarrow', 'XExtend')}
    expected_sources = {path: digest(Path(path)) for path in paths}
    expected_sources['Blend.xdl'] = digest(work / 'Blend.xdl')
    equal(direct['artifacts']['netmap']['sources'], expected_sources, 'direct import paths')
    equal(direct['trace'], alias['trace'], 'direct root trace')
    equal(direct['artifacts']['signature'], alias['artifacts']['signature'], 'direct signature')
    return {str(Path(p).relative_to(actual)): expected_sources[p] for p in paths}


def switch_source(work, exe, request, actual, engine, member):
    """Upgrade and undo an in-memory library edit under its actual absolute path."""
    active = dict(request, library_roots=[str(actual)], engine=engine)
    prior = work / 'frozen' / member
    original = dict(active, overlays={str(actual / member): prior.read_text()})
    sequence = [original, active, active, original]
    cold = [v1(work, exe, [job])[0] for job in sequence[:2]]
    warm = v1(work, exe, sequence)
    order = names(POINTS[0])
    trace = expected(list(rows(*POINTS[0])), engine)
    child = order[1 if member == MASK else 2]
    changed = [child, order[3]]
    old, new = [reply['artifacts']['ir']['definitions'][child] for reply in cold]
    require(old != new, f'{member} edit did not change IR')
    equal(old['signature'], new['signature'], f'{member} signature')
    if member == DELAY:
        a, b = [dict(item['signals']['stages']) for item in (old, new)]
        a.pop('next')
        b.pop('next')
        equal(a, b, 'delay state identity')
    for index, choice in enumerate((0, 1, 1, 0)):
        answer = warm[index]
        equal(answer['artifacts'], cold[choice]['artifacts'], f'{member} edit artifacts')
        equal(answer['trace'], trace, f'{member} edit behavior')
        equal(answer['trace'], cold[choice]['trace'], f'cold {member} behavior')
        equal(answer['artifacts']['netmap']['sources'][str(actual / member)],
              digest((prior, actual / member)[choice]), f'{member} edit provenance')
        rebuilt = (order, changed, [], changed)[index]
        equal(answer['rebuilt'], rebuilt, f'invalidated by {member} edit')
        equal(answer['reused'], [k for k in order if k not in rebuilt], f'{member} siblings')
        equal(answer['plan_reused'], index == 2, f'stale {member} plan')


def entrypoints(work, exe):
    """Same explicit root and key must give identical V1 reports and CLI traces."""
    groups = {f'std.{k}': f'candidate/std/{k}.xdl' for k in MEMBERS}
    leaves = [f'candidate/std/{name}.xdl' for name in MEMBERS.values()]
    source = 'Blend.xdl'
    args = {'root': [source, '--library-root', 'candidate'],
            'map': [source, *[arg for key, path in groups.items() for arg in ('--library', f'{key}={path}')]],
            'lib': ['Plain.xdl', *[arg for f in leaves for arg in ('--lib', f)]]}
    trace = expected(list(rows(*POINTS[0])), 'interpreter')
    signatures = []
    for mode, prefix in args.items():
        for flags in (['--emit', 'signature'], ['--sim', '10-3-2.jsonl']):
            run = subprocess.run([exe, *prefix, *flags], capture_output=True, cwd=work, text=True, timeout=20)
            equal((run.returncode, run.stderr), (0, ''), mode)
            if flags[0] == '--sim':
                equal([json.loads(s) for s in run.stdout.splitlines()], trace, mode)
            else:
                signature = json.loads(run.stdout)
                equal(signature.pop('source'), prefix[0], 'source path')
                signatures.append(signature)
    equal(signatures[1:], signatures[:1] * 2, 'signature with explicit aliases removed')
    req = dict(version=1, top=source, emit=EMIT, sim='10-3-2.jsonl')
    root, binding = [v1(work, exe, [dict(req, **opts)])[0]
                     for opts in [dict(library_roots=['candidate']), dict(libraries=groups)]]
    equal(root, binding, 'root vs key')
    trial = str(ROOT / 'experiments/stdlib')
    bad = [req, dict(req, library_roots=['candidate', trial]),
           dict(req, library_roots=[trial, 'candidate'])]
    rejects = v1(work, exe, bad, failures=True)
    codes = [r['diagnostic']['code'] for r in rejects]
    equal(codes, ['E_IMPORT', 'E_LIBRARY', 'E_LIBRARY'], 'explicit roots')
    for r in rejects:
        equal(r['diagnostic']['primary']['line'], 1, 'import position')
    return dict(modes=list(args), rejected=codes, signature=fingerprint(signatures[0]))


def names(point):
    w, f, n = point
    b = w - f + 1
    return [f'std$numeric$$XRoundEven$W${w}$F${f}', f'std$bits$$XMaskMerge$W${b}',
            f'std$queues$$XDelay$W${b}$N${n}', 'Blend']


def uncovered(point):
    w, f, n = point
    b = w - f + 1
    coverage = [('Blend.rnd', (w, f) in {(10, 3), (34, 8)}),
                ('Blend.mix', b in {8, 32}), ('Blend.pipe', (b, n) == (8, 2))]
    return [path for path, ok in coverage if not ok]


def delay_width(point, bounded):
    w, f, n = point
    frame = w - f + 2
    return frame * (n if bounded else n + 1)


def prior_state_limits(work, jit, requests, actual):
    """Pair the two new boundary points without rewriting the original archive."""
    prior = work / 'frozen' / DELAY
    for point, first_width in zip(STATE_LIMIT, (192, 130), strict=True):
        request = dict(requests[point], library_roots=[str(actual)],
                       overlays={str(actual / DELAY): prior.read_text()})
        error, restored = v1(work, jit, [dict(request, engine='orc'), request], failures=True)
        fault = error['diagnostic']
        equal((fault['code'], fault['instance'], error['trace']), ('E_TARGET', 'Blend.pipe', []),
              'original two-stage refusal')
        require(f'got {first_width} bits' in fault['message'], 'wrong first over-limit delay value')
        equal(restored['trace'], expected(list(rows(*point)), 'interpreter'), 'two-stage fallback')
        artifacts = restored['artifacts']
        equal(artifacts['netmap']['sources'][str(actual / DELAY)], digest(prior), 'original delay')
        delay = artifacts['ir']['definitions'][names(point)[2]]
        equal(max(n['width'] for n in delay['nodes']), delay_width(point, False), 'original peak')
        equal(delay['signals']['stages']['width'], delay_width(point, True), 'original stored bits')


def exercise(work, exe, requests, engine, points):
    jobs = [dict(requests[p], engine=engine) for p in points]
    initial = jobs[0]
    invalid = [dict(initial, params={'F': 10}), dict(initial, params={'N': 0}),
               dict(initial, overlays={str(work / 'Blend.xdl'): mutate((work / 'Blend.xdl').read_text())})]
    # A new process per cold request. In the hot stream follow each edit by
    # an identical request to verify both state reset and plan reuse.
    cold = [v1(work, exe, [job])[0] for job in jobs]
    queries = [j for job in jobs for j in (job, job)] + [initial, initial]
    for bad in invalid:
        queries.extend([bad, initial])
    stream = iter(v1(work, exe, queries, failures=True))
    bounded = digest(work / 'candidate' / DELAY) == digest(BOUNDED)
    previous = set()
    results = []
    for point, fresh in zip((*points, points[0]), (*cold, cold[0])):
        samples = list(rows(*point))
        order = names(point)
        equal(fresh['rebuilt'], order, 'cold rebuild')
        equal(fresh['reused'], [], 'unexpected reuse')
        equal(fresh['trace'], expected(samples, engine), 'oracle')
        equal(set(fresh['artifacts']), set(EMIT), 'artifact coverage')
        for member in (MASK, DELAY):
            equal(fresh['artifacts']['netmap']['sources'][f'candidate/{member}'],
                  digest(work / 'candidate' / member), member)
        definitions = fresh['artifacts']['ir']['definitions']
        equal(sorted(definitions), sorted(order), 'reachable definitions')
        pipe = definitions[order[2]]
        state = {k: s['width'] for k, s in pipe['signals'].items() if s['role'] == 'register'}
        equal(state, {'stages': delay_width(point, True)}, 'stored delay width')
        equal(max(node['width'] for node in pipe['nodes']), delay_width(point, bounded), 'peak delay width')
        notices = fresh.get('notices', [])
        equal([m['instance'] for m in notices], uncovered(point), 'verification range')
        require(all(m['code'] == 'N_UNVERIFIED_PARAMS' for m in notices), 'wrong notice')
        for repeated in (False, True):
            answer = next(stream)
            for key in ('artifacts', 'trace', 'notices'):
                equal(answer.get(key), fresh.get(key), f'hot {key} {point}')
            reused = [item for item in order if item in previous and (repeated or item != 'Blend')]
            equal(answer['reused'], reused, 'wrong reuse')
            equal(answer['rebuilt'], [item for item in order if item not in reused], 'wrong invalidation')
            equal(answer['plan_reused'], repeated, 'simulation plan reuse')
            previous = set(order)
            if not repeated:
                results.append(dict(params=list(point), reused=reused,
                                    notices=uncovered(point), samples=len(samples),
                                    artifacts=fingerprint(answer['artifacts']),
                                    samples_hash=fingerprint(answer['trace'][:-1])))
    diagnostics = []
    for reason in ('E_CONSTRAINT', 'E_PARAM', 'E_MISMATCH'):
        rejected, recovered = next(stream), next(stream)
        diag = rejected['diagnostic']
        equal(diag['code'], reason, 'first error')
        equal(diag['primary']['file'], 'Blend.xdl', 'error location')
        if reason == 'E_MISMATCH':
            event = diag['event']
            equal([event[k] for k in ('index', 'phase', 'signal', 'expected', 'actual')],
                  [8, 'after', 'valid_out', 0, 1], 'first transfer fault')
            equal(rejected['trace'], cold[0]['trace'][:7], 'successful prefix')
        equal((recovered['trace'], recovered['artifacts']),
              (cold[0]['trace'], cold[0]['artifacts']), 'recovery')
        equal(recovered['rebuilt'], ['Blend'] if reason == 'E_MISMATCH' else [], 'recovery build')
        diagnostics.append(dict(code=reason, at=diag['primary'], event=diag['event']))
    return results, diagnostics


def engines(work, compiler, jit, requests, points=POINTS):
    normal, errors = exercise(work, compiler, requests, 'interpreter', points)
    same, other_errors = exercise(work, jit, requests, 'interpreter', points)
    equal((same, other_errors), (normal, errors), 'interpreter build')
    bounded = digest(work / 'candidate' / DELAY) == digest(BOUNDED)
    supported = [p for p in points if delay_width(p, bounded) <= 128]
    native, native_errors = exercise(work, jit, requests, 'orc', supported)
    reference = [row for row in normal if tuple(row['params']) in supported]
    equal((native, native_errors), (reference, errors), 'ORC')
    wide = requests[WIDE]
    before = [v1(work, exe, [wide])[0] for exe in (compiler, jit)]
    equal(before[0], before[1], 'wide result')
    equal(before[0]['trace'], expected(list(rows(*WIDE)), 'interpreter'), 'wide oracle')
    limits = []
    refusals = [
        (compiler, requests[POINTS[0]], 'Blend', '--features llvm-orc'),
        (jit, wide, 'Blend.rnd', 'up to 128 bits, got 129 bits'),
    ]
    for point in points:
        if point not in supported:
            width = delay_width(point, bounded)
            refusals.append((jit, requests[point], 'Blend.pipe', f'up to 128 bits, got {width} bits'))
    for exe, req, node, fragment in refusals:
        error, recovery = v1(work, exe, [dict(req, engine='orc'), req], failures=True)
        diagnostic = error['diagnostic']
        equal((diagnostic['code'], diagnostic['instance'], error['trace']),
              ('E_TARGET', node, []), 'ORC refusal')
        require(fragment in diagnostic['message'], 'wrong ORC limit')
        equal(recovery['trace'], v1(work, exe, [req])[0]['trace'], 'explicit retry')
        limits.append(dict(instance=node, code='E_TARGET', message=diagnostic['message']))
    report = dict(points=normal, errors=errors, limits=limits,
                  wide_trace=fingerprint(before[0]['trace']))
    if bounded:
        report['orc_points'] = [list(p) for p in supported]
    return report
