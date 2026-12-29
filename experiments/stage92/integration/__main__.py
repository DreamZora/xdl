"""Replay the committed library candidate and compare the archived behavior."""
import argparse
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from xdl_tools.project import digest
from . import HERE, ROOT, BASE
from .check import (FROZEN, LIBRARY, checkout, engines, entrypoints, equal,
                    lock_upgrade, prepare)

ARCHIVE = HERE / 'results.json'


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


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--compiler', type=Path, default=ROOT / 'target/stage92/default/release/xdl')
    cli.add_argument('--jit', type=Path, default=ROOT / 'target/stage92/orc/release/xdl')
    cli.add_argument('--library-root', type=Path, default=LIBRARY)
    cli.add_argument('--write', action='store_true')
    args = cli.parse_args()
    normal, jit = (p.resolve(strict=True) for p in [args.compiler, args.jit])
    ids = dict(compiler=digest(normal), jit=digest(jit))
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        base, candidate = checkout(work, args.library_root.resolve())
        requests = prepare(work)
        report = dict(baseline=BASE, candidate=FROZEN, caller=digest(HERE / 'Blend.xdl'),
                      imports=entrypoints(work, normal), migration=lock_upgrade(work, normal, base, candidate),
                      engines=engines(work, normal, jit, requests))
        equal(entrypoints(work, jit), report['imports'], 'JIT source loading')
        equal(ids, dict(compiler=digest(normal), jit=digest(jit)), 'binary changed')
    if args.write:
        ARCHIVE.write_text(json.dumps(dict(programs=ids, checks=report), indent=2, sort_keys=True) + '\n')
    else:
        archive = json.loads(ARCHIVE.read_text())
        cross_build = archive['programs']['compiler'] != ids['compiler']
        equal(behavior(archive['checks'], cross_build), behavior(report, cross_build), 'archive')
        if archive['programs'] != ids:
            print('Alternative executable hashes', ids)
    print('PASS: imports, lock upgrade/rollback, cold/hot specialization, interpreter and ORC')


if __name__ == '__main__':
    main()
