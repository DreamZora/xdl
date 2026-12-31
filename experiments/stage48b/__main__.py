"""Rebuild, simulate, prove leaf equivalence, and measure the 48b migrations."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from ..syntax.verify_rtl import run
from . import check
from .baseline import rejects
from .hardware import equivalence, replay
from .models import FAULTS, SPEC, design, digest, prepare, simulate, simulate_parts


def probes(root, compiler, rejected):
    result = {}
    for op, probe in rejected.items():
        (root / "Probe.xum").write_text(probe["source"])
        vectors = []
        for a in range(256):
            signed = a if a < 128 else a-256
            for k in range(8):
                output = dict(shl=a << k, shr=a >> k, sar=signed >> k,
                              repeat=255 if signed < 0 else 0)[op]
                vectors.append((dict(a=a, k=k), dict(y=output & 255)))
        result[op] = simulate(root, [compiler, "Probe.xum"], SimpleNamespace(vectors=vectors))
    return result


def measure(root, compiler, key, variant, case, jobs):
    work = root / variant
    cmd = prepare(work, compiler, key, variant)
    sim = simulate(work, cmd, case)
    bad = root / (variant + "-bad")
    mutant = prepare(bad, compiler, key, variant, True)
    fault = simulate(bad, mutant, case, FAULTS[key])
    report = dict(sim=sim, source=check.source(key, variant)[1])
    if key == "cpu":
        report["parts"] = simulate_parts(work, compiler)
    report.update(replay(work, key, case, cmd, False, jobs))
    if variant != "explicit":
        report["equivalent"] = equivalence(work, key)
    report["fault"] = dict(sim=fault, **replay(bad, key, case, mutant, True, jobs))
    print(key, variant, sim["samples"], "samples plus first difference", FAULTS[key], flush=True)
    return report


def collect(root, compiler, linker, jobs, prior):
    baseline = check.load("baseline")
    result = {}
    if prior:
        check.require(rejects(root, compiler) == baseline["rejects"], "wrong old compiler")
    else:
        result.update(compiler=digest(compiler.read_bytes()),
                      probes=probes(root, compiler, baseline["rejects"]),
                      tools={tool: run(root, tool, flag).splitlines()[0] for tool, flag in
                             (("yosys", "-V"), ("iverilog", "-V"), ("clang", "--version"),
                              (linker, "--version"))})
    for key in SPEC:
        folder = root / key
        folder.mkdir()
        case, info = design(key, folder, linker)
        check.require(baseline[key]["model"] == info, "changed firmware, bus, or phase model")
        variants = check.VARIANTS[key]
        # Emit explicit SV first so each subsequent proof uses the same original.
        result[key] = {"explicit": measure(folder, compiler, key, "explicit", case, min(jobs, 4))}
        if prior:
            current = result[key]["explicit"]
            result[key] = {name: {k: obj[k] for k in ("mapping", "outputs")}
                           for name, obj in (("explicit", current), ("bad", current["fault"]))}
        else:
            with ThreadPoolExecutor(max_workers=max(1, jobs // 4)) as pool:
                pending = {v: pool.submit(measure, folder, compiler, key, v, case, min(jobs, 4))
                           for v in variants[1:]}
                result[key].update({v: future.result() for v, future in pending.items()})
    if not prior:
        check.verify(result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--jobs", type=int, default=4, choices=range(1, 9))
    parser.add_argument("--linker", default="ld.lld-21")
    parser.add_argument("--prior", action="store_true", help="old compiler and explicit projects only")
    parser.add_argument("--json", type=Path, help="save a new report instead of comparing")
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        result = collect(Path(tmp), args.compiler.resolve(), args.linker, args.jobs, args.prior)
    if args.json:
        args.json.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    else:
        check.require(result == check.load("prior" if args.prior else "results"), "report changed")


if __name__ == "__main__":
    main()
