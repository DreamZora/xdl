"""Replay the committed library candidate and compare the archived behavior."""
import argparse
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from xdl_tools.project import digest
from . import HERE, ROOT, BASE, POINTS
from .check import (BOUNDARIES, FROZEN, LIBRARY, adopted, checkout, engines, entrypoints,
                    equal, lock_upgrade, manifest, prepare, sources, switch_mask)

ARCHIVE = HERE / 'results.json'
ADOPTION = HERE / 'adoption.json'


def behavior(report, cross_build):
    if not cross_build:
        return report
    # Project keys incorporate the compiler digest. Require actual invalidation
    # on both runs, but compare the exact key only for the same executable.
    data = deepcopy(report)
    before, after = [data['migration'][p].pop('key') for p in ('before', 'after')]
    if before == after:
        raise ValueError('candidate did not invalidate project cache')
    return data


def compare(archive, report, ids, alternate=None):
    cross_build = archive['programs']['compiler'] != ids['compiler']
    reference = behavior(archive['checks'], cross_build)
    actual = behavior(report, cross_build)
    # The input port sizing fix changes exactly two LimitStage artifacts.
    # Always check both as a pair against one known build, in both directions.
    if cross_build and alternate:
        for side in ('before', 'after'):
            old = reference['migration'][side]['outputs']
            new = alternate['checks']['migration'][side]['outputs']
            if actual['migration'][side]['outputs'] == new:
                for key in ('sv', 'netmap'):
                    old[key] = new[key]
    for k in reference:
        equal(actual[k], reference[k], k)
    equal(set(actual), set(reference), 'report sections')


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--compiler', type=Path, default=ROOT / 'target/stage92/default/release/xdl')
    cli.add_argument('--jit', type=Path, default=ROOT / 'target/stage92/orc/release/xdl')
    cli.add_argument('--library-root', type=Path, help='run the adopted mask implementation from this root')
    cli.add_argument('--write', action='store_true')
    args = cli.parse_args()
    normal, jit = (p.resolve(strict=True) for p in [args.compiler, args.jit])
    ids = dict(compiler=digest(normal), jit=digest(jit))
    live = args.library_root.resolve(strict=True) if args.library_root else None
    archive_path, alternate = (ADOPTION, ARCHIVE) if live else (ARCHIVE, ADOPTION)
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        points = POINTS
        if live:
            base, candidate, accepted = adopted(work, live)
            points += BOUNDARIES
        else:
            base, candidate = checkout(work, LIBRARY)
        requests = prepare(work)
        report = dict(baseline=BASE, candidate=FROZEN, caller=digest(HERE / 'Blend.xdl'),
                      imports=entrypoints(work, normal), migration=lock_upgrade(work, normal, base, candidate),
                      engines=engines(work, normal, jit, requests, points))
        equal(entrypoints(work, jit), report['imports'], 'JIT source loading')
        if live:
            job = requests[POINTS[0]]
            report['direct_sources'] = sources(work, normal, job, live)
            equal(sources(work, jit, job, live), report['direct_sources'], 'JIT direct sources')
            for exe, engine in ((normal, 'interpreter'), (jit, 'interpreter'), (jit, 'orc')):
                switch_mask(work, exe, job, live, engine)
            equal(manifest(live), accepted, 'live source mutation')
        equal(ids, dict(compiler=digest(normal), jit=digest(jit)), 'binary changed')
    if args.write:
        archive_path.write_text(json.dumps(dict(programs=ids, checks=report), indent=2, sort_keys=True) + '\n')
    else:
        archive = json.loads(archive_path.read_text())
        compare(archive, report, ids, json.loads(alternate.read_text()))
        if archive['programs'] != ids:
            print('Alternative executable hashes', ids)
    print('PASS:', live or FROZEN[:8], 'imports, lock upgrade/rollback, cold/hot specialization, interpreter and ORC')


if __name__ == '__main__':
    main()
