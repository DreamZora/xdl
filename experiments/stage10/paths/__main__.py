"""Rebuild and audit three real Xumi designs at the 10a mapping corner."""
import argparse
import json
from pathlib import Path
import shutil
from tempfile import mkdtemp

from ...project_manifest.targets import resolve
from ...stage7d.measure import digest, version
from .. import PROJECT, ROOT
from ..__main__ import record
from ..build import libraries
from . import HERE, TOPS
from .mapping import bind, export, synth
from .sta import analyze


def audit(work, evidence, target, meta):
    unit = meta["top"]
    resources, registers, aliases = bind(work, meta, target.primitive.config)
    files = {p.name: digest(p) for p in sorted(work.iterdir()) if p.suffix in (".xdl", ".hex", ".xdlt")}
    files.update({k: digest(work/k) for k in ("design.netmap", "design.rtlil", "design.timing",
                                             "map.ys", "map.lib", "cells.json", "mapped.v")})
    if {k: v for k, v in files.items() if k.endswith(".xdl")} != meta["sources"]:
        raise ValueError("source snapshot drift")
    evidence.mkdir()
    scenes, elapsed = analyze(work, evidence, meta, target, registers, aliases, files)
    for name in ("base.xdlt", "stale.log"):
        shutil.copyfile(work/name, evidence/name)
    record(evidence/"endpoints.json", aliases)
    base = scenes["base"]
    print(unit, base["observed"], "checks, min/max slack (ns)",
          base["min"]["slack_ns"], base["max"]["slack_ns"],
          "violations", base["min"]["violations"] + base["max"]["violations"], flush=True)
    return dict(resources=resources, files=files, scenes=scenes, stale="E_STALE_MAP",
                unconstrained_io=meta["timing"]["unconstrained_io"]), elapsed


def compare(evidence):
    def snapshot(folder):
        report = json.loads((folder/"report.json").read_text())
        del report["tools"]["compiler"]
        return report, {p.relative_to(folder): digest(p) for p in folder.glob("*/*") if p.is_file()}

    if snapshot(evidence) != snapshot(HERE/"evidence"):
        raise ValueError("project inputs, mapped artifacts, coverage or timing observations changed")
    print("Archived engineering path checks reproduced")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=ROOT/"target/release/xumi")
    parser.add_argument("--libs", type=Path, required=True)
    parser.add_argument("--out", type=Path, default=ROOT/"target/stage10/paths")
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    compiler = args.compiler.resolve(strict=True)
    target = resolve(PROJECT)
    corner = target.device.config["map_corner"]
    library = libraries(args.libs.resolve(), target.device.config)[corner]
    abc = shutil.which("yosys-abc")
    if not abc:
        parser.error("yosys-abc must be on PATH")
    tools = dict(compiler=digest(compiler), xumi=version(compiler, "--version"),
                 sta=version("sta", "-version"), yosys=version("yosys", "-V"), abc=digest(Path(abc)))
    if target.toolchain.config["sta_version"] != tools["sta"]:
        raise ValueError("unsupported report format")
    args.out.mkdir(parents=True, exist_ok=True)
    root = Path(mkdtemp(dir=args.out.resolve(), prefix="run-"))
    print("Raw results", root, flush=True)
    evidence = root/"evidence"
    evidence.mkdir()
    designs = {}
    for unit in TOPS:
        work = root/unit
        work.mkdir()
        meta = export(work, unit, compiler)
        mapping = synth(work, unit, library)
        designs[unit], sta = audit(work, evidence/unit, target, meta)
        record(work/"external_seconds.json", dict(yosys_including_abc=mapping, opensta=sta))
    if digest(compiler) != tools["compiler"]:
        raise ValueError("compiler changed during the run")
    record(evidence/"report.json", dict(schema=1, level="L2", tools=tools, corner=corner,
                                        clock="ideal", extracted_parasitics=False, designs=designs))
    if args.compare:
        compare(evidence)


if __name__ == "__main__":
    main()
