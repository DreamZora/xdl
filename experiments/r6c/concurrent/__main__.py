"""Replay each fixed two-slot trace and independently reconstruct all memory effects."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ...baselines import runner
from ...example_history import ROOT as HISTORY
from ...stage5.runner import edit
from ...stage7a.runner import invoke
from ...stage7d.measure import digest, version
from . import VECTORS, timeline
from .audit import audit
from .faults import SOFTWARE, negative
from .hardware import FAULTS, SPEC, replay


def software(directory, engines, ids, rows, tags, reference):
    case = runner.interface(SPEC, rows)
    command = runner.project(directory, engines["interpreter"], SPEC, source_root=HISTORY)
    command.extend(("-P", f"IDS={ids}"))
    vectors = runner.vectors_text(case)
    if sha256(vectors.encode()).hexdigest() != VECTORS[ids]:
        raise ValueError("input or oracle drift")
    (directory/"vectors.jsonl").write_text(vectors)
    top = directory/command[1]
    source = top.read_text()
    faults = {}
    for engine, binary in engines.items():
        cmd = [binary, *command[1:]]
        observed = runner.simulation(directory, cmd, engine, rows)
        if audit(observed, ids, tags) != reference:
            raise ValueError(f"IDS={ids} {engine}: independent ledger mismatch")
        for name, (original, changed, first) in (SOFTWARE | FAULTS).items():
            top.write_text(edit(source, original, changed))
            process = invoke(directory, cmd, "--sim", "vectors.jsonl", "--engine", engine,
                             "--batch-size", "64", timeout=60)
            location = runner.check_fault(process, cmd, case, first)
            sample, phase, pin, want, got = first
            if rows[sample-1][2 if phase == "before" else 1][pin] != want or want == got:
                raise ValueError(f"invalid expected fault {first}")
            fault = dict(first_difference=list(first), diagnostic=location,
                         injection=source[:source.index(original)].count("\n")+1)
            if faults.setdefault(name, fault) != fault:
                raise ValueError(f"IDS={ids} {name}: inconsistent first difference")
        top.write_text(source)
    return faults


def verify(ids, engines, quick):
    rows, tags = timeline(ids)
    reference = audit(rows, ids, tags)
    report = dict(ids=ids, vectors_sha256=VECTORS[ids], **reference,
                  counterexamples=negative(rows, ids, tags))
    with TemporaryDirectory() as tmp:
        report["mutations"] = software(Path(tmp), engines, ids, rows, tags, reference)
    if not quick:
        hw = replay(engines["interpreter"], ids, rows)
        if hw["vectors_sha256"] != VECTORS[ids] or hw["samples"] != len(rows):
            raise ValueError(f"IDS={ids}: hardware replay used a different trace")
        for name in FAULTS:
            if hw["faults"][name]["first_difference"] != report["mutations"][name]["first_difference"]:
                raise ValueError(f"IDS={ids} {name}: diagnostic drift")
        report["hardware"] = hw
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--orc", type=Path)
    parser.add_argument("--quick", action="store_true", help="skip hardware only")
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    engines = {"interpreter": args.compiler.resolve(strict=True)}
    if args.orc:
        engines["orc"] = args.orc.resolve(strict=True)
    paths = {Path(p).name: HISTORY/p for p in SPEC.SOURCES} | engines
    if args.json and args.json.resolve() in paths.values():
        parser.error("output must differ from source and compiler")
    fingerprints = {k: digest(v) for k, v in paths.items()}
    tools = {name: version(path, "--version") for name, path in engines.items()}
    if not args.quick:
        tools.update(yosys=version("yosys", "-V"), iverilog=version("iverilog", "-V"),
                     vvp=version("vvp", "-V"))
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = {str(i): pool.submit(verify, i, engines, args.quick) for i in (1, 2)}
        profiles = {name: task.result() for name, task in jobs.items()}
    if profiles["1"]["jobs"] != profiles["2"]["jobs"]:
        raise ValueError("inconsistent completion or physical write history")
    if any(fingerprints[k] != digest(p) for k, p in paths.items()):
        raise ValueError("source or compiler changed during execution")
    report = dict(fingerprints=fingerprints, tools=tools, profiles=profiles, quick=args.quick)
    if args.json:
        args.json.write_text(json.dumps(report, indent=2, sort_keys=True)+"\n")
    for name, result in profiles.items():
        print("DmaPair IDS="+name, *engines, result["protocol"]["samples"], "cycles",
              result["coverage"], *result.get("hardware", {}).get("targets", {}))


if __name__ == "__main__":
    main()
