"""Replay the 87 selection and decode cases through native.coding."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import gzip
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from ..stage78lang.replay import call, digest, require
from ..stage80direct import prepare
from ..stage80select import addresses
from ..stage80select.__main__ import component, faults, identify, tools
from ..stage80select.parameterized import ALL
from . import CODING, REFERENCE, audit


def build(compiler, orc, jobs, work):
    report = dict(identity=identify(compiler, orc), tools=tools(), reference=digest(REFERENCE))
    candidate = Path(shutil.copy2(compiler, work))
    require(digest(candidate) == digest(compiler), "wrong compiler")
    lib = work / "stdlib"
    report["sources"] = prepare(compiler.parent / "stdlib", lib)
    faults(report, candidate, orc, coding=CODING)
    (work / "Private.xdl").write_text("""import native.coding as C
module Private(in idx: uint[2], out ok: bit) {
    inst probe = C.XIndexValid(index = idx)
    drive ok = probe.valid
}
""")
    error = call(work, candidate, "Private.xdl", "--library-root", lib, "--emit", "signature", fails=True)
    report["private"] = error.replace(str(lib), "stdlib")

    def run(case):
        members = {"check": ("XIndexValid", dict(N=case.n))}
        if not case.w:
            members["addr"] = ("XPad64", dict(W=addresses(case.n)))
        with TemporaryDirectory() as tmp:
            return component(Path(tmp), candidate, orc, case, coding=CODING, members=members)

    with ThreadPoolExecutor(jobs) as pool:
        report["cases"] = {case.key: row for case, row in zip(ALL, pool.map(run, ALL), strict=True)}
    require(report["sources"] == {str(p.relative_to(lib)): digest(p) for p in lib.rglob("*.xdl")},
            "candidate changed")
    require(report["identity"] == identify(compiler, orc) and digest(candidate) == digest(compiler),
            "modified kit or compiler")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("compiler", "orc", "out"):
        parser.add_argument("--" + arg, type=Path, required=True)
    parser.add_argument("--jobs", type=int, default=1)
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        report = build(args.compiler.resolve(strict=True), args.orc.resolve(strict=True), args.jobs, Path(tmp))
    summary = audit(report)
    with args.out.open("xb") as file:
        file.write(gzip.compress(json.dumps(report, sort_keys=True, separators=(",", ":")).encode(), mtime=0))
    print(summary)


if __name__ == "__main__":
    main()
