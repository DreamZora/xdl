"""Replay the committed library candidate and compare the archived behavior."""
import argparse
from copy import deepcopy
import json
from pathlib import Path
from shutil import copyfile, copytree
from tempfile import TemporaryDirectory

from experiments.evidence_output import new_report, save_report
from xumi_tools.project import digest
from . import HERE, ROOT, BASE, POINTS
from .check import (BOUNDARIES, DELAY, FROZEN, LIBRARY, MASK, OPTIMIZED, STATE_LIMIT, adopted,
                    checkout, engines, entrypoints, equal, lock_upgrade, manifest, prepare,
                    prior_state_limits, sources, switch_source)

ARCHIVE = HERE / 'results.json'
ADOPTION = HERE / 'adoption.json'
RELEASE = HERE / 'release.json'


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
    cli.add_argument('--compiler', type=Path, default=ROOT / 'target/release/xumi')
    cli.add_argument('--jit', type=Path, default=ROOT / 'target/stage92/finalorc/release/xdl')
    cli.add_argument('--library-root', type=Path, help='run the selected implementation from this root')
    cli.add_argument('--mask-only', action='store_true', help='check the intermediate mask with the original delay')
    cli.add_argument('--write', type=new_report, metavar='NEW_FILE')
    args = cli.parse_args()
    normal, jit = (p.resolve(strict=True) for p in [args.compiler, args.jit])
    ids = dict(compiler=digest(normal), jit=digest(jit))
    live = args.library_root.resolve(strict=True) if args.library_root else None
    archive_path = ADOPTION if args.mask_only else RELEASE if live else ARCHIVE
    alternate = ADOPTION if archive_path == ARCHIVE else ARCHIVE
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        points = POINTS
        if args.mask_only and not live:
            live = work / 'intermediate'
            copytree(LIBRARY, live)
            copyfile(OPTIMIZED, live / MASK)
        if live:
            base, candidate, accepted = adopted(work, live, args.mask_only)
            points += BOUNDARIES
            if not args.mask_only:
                points += STATE_LIMIT
        else:
            base, candidate = checkout(work, LIBRARY)
        requests = prepare(work)
        report = dict(baseline=BASE, candidate=FROZEN, caller=digest(HERE / 'Blend.xum'),
                      imports=entrypoints(work, normal), migration=lock_upgrade(work, normal, base, candidate),
                      engines=engines(work, normal, jit, requests, points))
        equal(entrypoints(work, jit), report['imports'], 'JIT source loading')
        if live:
            job = requests[POINTS[0]]
            report['direct_sources'] = sources(work, normal, job, live)
            equal(sources(work, jit, job, live), report['direct_sources'], 'JIT direct sources')
            for exe, engine in ((normal, 'interpreter'), (jit, 'interpreter'), (jit, 'orc')):
                for member in ((MASK,) if args.mask_only else (MASK, DELAY)):
                    switch_source(work, exe, job, live, engine, member)
            if not args.mask_only:
                prior_state_limits(work, jit, requests, live)
            equal(manifest(live), accepted, 'live source mutation')
        equal(ids, dict(compiler=digest(normal), jit=digest(jit)), 'binary changed')
    if args.write:
        data = dict(programs=ids, checks=report)
        save_report(args.write, json.dumps(data, indent=2, sort_keys=True) + '\n')
    else:
        archive = json.loads(archive_path.read_text())
        compare(archive, report, ids, json.loads(alternate.read_text()))
        if archive['programs'] != ids:
            print('Alternative executable hashes', ids)
    name = 'mask only' if args.mask_only else live or FROZEN[:8]
    print('PASS:', name, 'imports, lock upgrade/rollback, cold/hot specialization, interpreter and ORC')


if __name__ == '__main__':
    main()
