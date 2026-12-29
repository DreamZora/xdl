"""Probe the ORC width boundary without adding synthesis claims."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.legacy_release import source as v1_source
from . import products
from .runner import HERE, prepare
from ..rtl_map.audit import require
from ..stage6a.oracle import vectors_text
from ..stage7d.measure import digest
from ..stage22.project import refusal
from ..stage46b.runner import simulate
from ..syntax.verify_rtl import ROOT


def widths():
    # Adjacent to both the 128-bit output and intermediate limits.
    return sorted({(a, 63) for a in range(1, 66)} | {(63, b) for b in range(1, 66)}
                  | {(64, 64), (64, 65), (65, 64), (65, 65), (65, 1), (127, 1), (129, 65)})


def sweep(exe, jit):
    rejected = {}
    count = checked = 0
    log = sha256()
    with TemporaryDirectory(prefix="xdl-product-range-") as tmp:
        work = Path(tmp)
        cmd, files = prepare(work, exe, "Products")
        hashes = {str(p): digest(work/p) for p in files}
        for a, b in widths():
            case = products(a, b)
            data = vectors_text(case)
            log.update(f"{a},{b}\n".encode() + data.encode())
            (work/"vectors.jsonl").write_text(data)
            args = [*cmd, "-P", f"A={a}", "-P", f"B={b}"]
            simulate(work, args, case, "interpreter", None)
            count += len(case.vectors)
            args[0] = jit
            if max(a+64, a+b) <= 128:
                simulate(work, args, case, "orc", None)
                checked += len(case.vectors)
            else:
                rejected[f"{a}x{b}"] = refusal(work, [*args, "--sim", "vectors.jsonl", "--engine", "orc"],
                                              "E_TARGET", "up to 128 bits")
        require(hashes == {str(p): digest(v1_source(p)) for p in files}, "source drift")
    return dict(cases=len(widths()), samples=count, orc_samples=checked, refused=rejected, files=hashes,
                vectors=log.hexdigest(), compiler=digest(exe), orc=digest(jit))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=Path("target/release/xdl"))
    cli.add_argument("--orc", type=Path, required=True)
    cli.add_argument("--compare", action="store_true")
    cli.add_argument("--json", type=Path)
    args = cli.parse_args()
    exe = args.compiler.resolve(strict=True)
    orc = args.orc.resolve(strict=True)
    report = sweep(exe, orc)
    print(report["cases"], report["samples"], report["orc_samples"], list(report["refused"]))
    text = json.dumps(report, sort_keys=True, indent=2)+"\n"
    if args.compare:
        require((ROOT/HERE/"sweep.json").read_text() == text, "different range report")
    if args.json:
        protected = {exe, orc, *(ROOT/p for p in report["files"]), *(v1_source(p) for p in report["files"])}
        if args.json.resolve() in protected:
            cli.error("use a separate report path")
        args.json.write_text(text)


if __name__ == "__main__":
    main()
