"""Replay the identical full traces with the interpreter and explicit LLVM ORC."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from ..axi_lite.replay import simulation
from ..baselines.runner import check_fault
from ..stage6a.oracle import vectors_text
from ..stage7a.runner import invoke
from . import check
from .models import FAULTS, SPEC, design, digest, prepare, simulate


def compare(root, compiler, jit, linker):
    baseline = check.load("baseline")
    report = dict(interpreter=digest(compiler.read_bytes()), orc=digest(jit.read_bytes()))
    for key in SPEC:
        group = report[key] = {}
        case, info = design(key, root, linker)
        check.require(info == baseline[key]["model"], "model changed")
        for variant in check.VARIANTS[key]:
            work = root / f"{key}-{variant}"
            cmd = prepare(work, compiler, key, variant)
            (work / "vectors.jsonl").write_text(vectors_text(case))
            simulation(work, [jit, *cmd[1:]], "orc", case.vectors)
            result = group[variant] = simulate(work, cmd, case)
            check.require(result["vectors_sha256"] == info["vectors_sha256"], "trace changed")
            bad = root / f"{key}-{variant}-bad"
            cmd = prepare(bad, compiler, key, variant, True)
            fault = FAULTS[key]
            result["fault"] = simulate(bad, cmd, case, fault)
            short = SimpleNamespace(vectors=case.vectors[:fault[0]])
            result["sources"] = {p.name: digest(p.read_bytes()) for p in work.glob("*.xdl")}
            proc = invoke(bad, [jit, *cmd[1:]], "--sim", "vectors.jsonl", "--engine", "orc",
                          "--batch-size", "64", timeout=90)
            check.require(result["fault"]["diagnostic"] == check_fault(proc, cmd, short, fault),
                          "inconsistent engine diagnostics")
            print(key, variant, info["samples"], "samples, interpreter + ORC, fault", fault, flush=True)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--orc", type=Path, required=True)
    parser.add_argument("--linker", default="ld.lld-21")
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        report = compare(Path(tmp), args.compiler.resolve(), args.orc.resolve(), args.linker)
    if args.json:
        args.json.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    else:
        check.require(report == check.load("engines"), "paired engine results changed")


if __name__ == "__main__":
    main()
