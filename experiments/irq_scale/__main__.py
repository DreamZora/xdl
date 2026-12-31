"""Replay the hierarchical interrupt fabric as Xumi, RTL and synthesized netlists."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..mcu.replay import run
from ..stage7d.measure import digest, version
from . import generate, model
from .faults import mutations


def project(folder, banks, binaries, quick):
    generate.materialize(folder, banks)
    design = model.design(banks)
    rows, events = model.suite(banks, quick=quick)
    result, _ = run(folder, binaries, design, rows, quick=quick)
    if result["children"] != banks*33:
        raise ValueError("wrong number of child instances")
    manifest = folder / "project.json"
    if json.loads(manifest.read_text())["sources"] != result["sources"]:
        raise ValueError("source manifest drifted")
    result.update(events=events, manifest_sha256=digest(manifest))
    if not quick and banks == 32:
        result["faults"] = mutations(folder, design[0], binaries, rows)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--orc", type=Path)
    parser.add_argument("--quick", action="store_true", help="nine Xumi samples at 32 banks")
    parser.add_argument("--banks", type=int, choices=range(1, 33), help="only this configuration")
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    binaries = {"interpreter": args.compiler.resolve(strict=True)}
    if args.orc:
        binaries["orc"] = args.orc.resolve(strict=True)
    if args.json and args.json.resolve() in binaries.values():
        parser.error("choose a separate output path")
    hashes = {k: digest(v) for k, v in binaries.items()}
    tools = [version(binaries["interpreter"], "--version")]
    if not args.quick:
        tools.extend(version(t, "-V") for t in ("iverilog", "yosys"))
    report = dict(quick=args.quick, binaries=hashes, tools=tools, projects={})
    profiles = [args.banks] if args.banks else [32] if args.quick else [30, 31, 32]
    for count in profiles:
        with TemporaryDirectory() as tmp:
            result = project(Path(tmp), count, binaries, args.quick)
        report["projects"][str(count)] = result
        print(f"{count} banks, {result['children']} children, {result['samples']} samples, "
              f"{len(binaries) + (0 if args.quick else 4)} paths", flush=True)
    if hashes != {k: digest(v) for k, v in binaries.items()}:
        raise ValueError("compiler changed during replay")
    if args.json:
        args.json.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
