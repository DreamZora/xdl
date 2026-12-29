"""Exercise actual experiment files, including the alternate import key and private member."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import gzip
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from ..release_std.boundaries import validity
from ..stage78lang.replay import call, digest, require
from ..stage80select import addresses
from ..stage80select.__main__ import component, faults, tools
from ..stage80select.parameterized import ALL
from ..stage80direct import BASE
from . import REFERENCE, audit, sources


def exercise(candidate, orc, key, pool):
    record = {}
    faults(record, candidate, orc, coding=key)
    with TemporaryDirectory() as tmp:
        wd = Path(tmp)
        (wd / "Private.xdl").write_text(f"""import {key} as C
module Private(in idx: uint[2], out ok: bit) {{
    inst probe = C.XIndexValid(index = idx)
    drive ok = probe.valid
}}
""")
        error = call(wd, candidate, "Private.xdl", "--library-root", candidate.parent/"stdlib",
                     "--emit", "signature", fails=True)
        require("E_VISIBILITY" in error and "XIndexValid" in error, "exported private helper")
        record["private"] = error.replace(str(candidate.parent/"stdlib"), "stdlib")

    def run(case):
        members = {"check": ("XIndexValid", dict(N=case.n))}
        if not case.w:
            members["addr"] = ("XPad64", dict(W=addresses(case.n)))
        with TemporaryDirectory() as tmp:
            return component(Path(tmp), candidate, orc, case, coding=key, members=members)

    record["cases"] = {case.key: row for case, row in zip(ALL, pool.map(run, ALL), strict=True)}
    return record


def collect(compiler, orc, baseline, root, jobs):
    for name in ("std/coding.xdl", "std/XMux.xdl", "std/XOneHotDecode.xdl", "std/XPad64.xdl"):
        require(digest(baseline / name) == BASE[name], "wrong 1.0 input: " + name)
    meta = dict(compiler=digest(compiler), orc=digest(orc), source=sources(root), tools=tools())
    with TemporaryDirectory() as tmp, ThreadPoolExecutor(jobs) as pool:
        # The original test driver binds the library root next to the binary.
        work = Path(tmp)
        trial = work / "stdlib"
        shutil.copytree(root, trial)
        candidate = Path(shutil.copy2(compiler, work))
        require(digest(candidate) == meta["compiler"] and sources(trial) == meta["source"], "staging")
        masks = {name: validity(candidate, baseline, trial, name == "XOneHotDecode")
                 for name in ("XMux", "XOneHotDecode")}
        runs = {key: exercise(candidate, orc, key, pool) for key in REFERENCE}
        require(digest(candidate) == meta["compiler"] == digest(compiler) and
                digest(orc) == meta["orc"] and sources(trial) == meta["source"] == sources(root),
                "modified input")
    return dict(**meta, masks=masks, runs=runs)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for key in ("compiler", "orc", "baseline", "root", "out"):
        cli.add_argument("--" + key, type=Path, required=True)
    cli.add_argument("--jobs", type=int, default=2)
    args = cli.parse_args()
    data = collect(*(p.resolve(strict=True) for p in
                     (args.compiler, args.orc, args.baseline, args.root)), args.jobs)
    summary = audit(data, args.root, digest(args.compiler), digest(args.orc))
    with args.out.open("xb") as stream:
        blob = json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
        stream.write(gzip.compress(blob, mtime=0))
    print(summary)
