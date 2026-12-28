"""Reproduce F48 on the frozen static program and exercise a separately built fix."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path

from . import HERE, RC, create, digest, inputs, require
from .output import CASES, cases
from .physical import relocation
from .sessions import exercise


def one(compiler, work, rc):
    source = work/"工程 原始"
    create(source)
    edits = exercise(compiler, source)
    hardware = relocation(compiler, source, work/"移入后")
    checks = cases(compiler, work/"emit", rc)
    return dict(sessions=edits, hardware=hardware), checks


def paired(baseline, compiler, out):
    require(digest(baseline) == RC, "expected the frozen RC1 static executable")
    out.mkdir(parents=True)
    old, old_cases = one(baseline, out/"rc1", True)
    new, new_cases = one(compiler, out/"fixed", False)
    require(old == new, "unexpected session, binding or physical simulation change")
    changed = sorted(key for key in old_cases if old_cases[key] != new_cases[key])
    require(changed == sorted(r[0] for r in CASES if r[3] == "prefix"),
            "unexplained or missing change in -o")
    return dict(rc1=RC, compiler=digest(compiler),
                inputs={k: sha256(v.encode()).hexdigest() for k, v in inputs().items()},
                shared=new, outputs=dict(rc1=old_cases, fixed=new_cases), changed=changed)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    report = paired(args.baseline.resolve(strict=True), args.compiler.resolve(strict=True), args.out.resolve())
    (args.out/"results.json").write_text(json.dumps(report, indent=2, sort_keys=True)+"\n")
    print("compiler", report["compiler"])
    print("sessions", dict(Counter(v.get("error", "ok") for v in report["shared"]["sessions"].values())))
    print("changed", report["changed"])
    if args.compare:
        expected = json.loads((HERE/"results.json").read_bytes())
        require(report == dict(expected, compiler=report["compiler"]), "results changed")


if __name__ == "__main__":
    main()
