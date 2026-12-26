"""Measure M-tier elaboration, first accepted claim and entire checked replay."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..interconnect.measure import benchmark, build, environment
from ..stage7d.measure import digest
from . import generate, model


def measure(work, banks, binaries):
    top = generate.materialize(work, banks)
    graph = model.design(banks)[1]
    sources = ["IrqTree.xdl", "IrqBank.xdl", "IrqCell.xdl"]
    project, args = build(work, binaries["interpreter"], sources, top=top,
                          graph=graph, children=banks*33)
    if project["counts"]["register_bits"] != banks*64:
        raise ValueError("unexpected cost of enable and pending bits")
    if banks == 32:
        rows, _ = model.suite(banks, quick=False)
        events = [(i, "accepted") for i, (pins, _, pre) in enumerate(rows, 1)
                  if not pins["rst"] and pre["accepted"]]
        project["simulation"] = benchmark(work, sources, args, binaries, rows, "claim", events)
    return project


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--orc", type=Path)
    parser.add_argument("--json", type=Path, required=True)
    args = parser.parse_args()
    binaries = {"interpreter": args.compiler.resolve(strict=True)}
    if args.orc:
        binaries["orc"] = args.orc.resolve(strict=True)
    if args.json.resolve() in binaries.values():
        parser.error("choose a separate output path")
    report = environment(binaries, Path(generate.__file__))
    for count in (30, 31, 32):
        with TemporaryDirectory() as tmp:
            project = measure(Path(tmp), count, binaries)
        report["projects"][str(count)] = project
        print(f"{count} banks: {project['counts']['children']} children", flush=True)
    if any(digest(v) != report["binaries"][k]["sha256"] for k, v in binaries.items()):
        raise ValueError("compiler changed during run")
    args.json.write_text(json.dumps(report, sort_keys=True, indent=2) + "\n")


if __name__ == "__main__":
    main()
