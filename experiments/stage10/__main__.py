"""Repeat the Stage 10a mapping, path checks, timing edit and fault injections."""
import argparse
from pathlib import Path
import json
import shutil
import sys
from tempfile import mkdtemp

from ..stage7d.measure import digest, version
from ..syntax.verify_rtl import run
from . import CHECKS, FORMATS, ROOT
from .analyze import FAULTS, analyze, check_rejection, validate_scenes
from .build import libraries, map_design, prepare


def record(path, obj):
    path.write_text(json.dumps(obj, sort_keys=True, indent=2)+"\n")


def matrix(path, columns):
    lines = ["\t".join(["launch", "capture", "mode", *columns])]
    for key in CHECKS:
        lines.append("\t".join([*key, *(v.get(key, "missing") for v in columns.values())]))
    path.write_text("\n".join(lines)+"\n")


def verify_design(work, fmt, project, views, target, base, evidence):
    config = target.toolchain.config
    mapper = target.device.config["map_corner"]
    mapping = map_design(work, fmt, views[mapper], base, target.primitive.config)
    folder = work / fmt
    dest = evidence / fmt
    dest.mkdir()
    shutil.copyfile(folder/"mapped.v", dest/"mapped.v")
    record(dest/"mapping.json", mapping)
    scenes, columns, failures = {}, {}, []
    clocks = {name: json.loads((work/f"{name}.netmap").read_bytes())["timing"]
              for name in ("base", "tight")}
    for corner, view in views.items():
        table = {}
        for label in ("base", "tight", *FAULTS):
            flags = "tight" if label == "tight" else "base"
            summary, values = analyze(folder, corner, view, config, mapping, label, clocks[flags])
            key = corner + "-" + label
            columns[key] = table[label] = values
            scenes[key] = summary
            if label in FAULTS and corner == mapper:
                shutil.copyfile(folder/f"{key}.sdc", dest/f"{label}.sdc")
        bad = validate_scenes(table)
        if any(not (a in mapping["aliases"] and b in mapping["aliases"] and mode == "max")
               for a, b, mode in bad):
            raise ValueError(f"{corner}: unexpected violation outside setup between registers")
        if bad:
            key = corner + "-tight"
            worst = scenes[key]["max"]
            a, b = worst["worst"]
            path = dict(scene=key, **worst, source=project["source"], instance=project["top"],
                        launch=mapping["aliases"][a], capture=mapping["aliases"][b],
                        clock=clocks["tight"]["clocks"][0]["sources"])
            failures.append(path)
            report = (folder/f"{key}.log").read_text().splitlines()
            excerpt = "\n".join(report[worst["log_line"]-1:]).split("\nCHECK ")[0]
            (dest/f"{key}.txt").write_text(excerpt.rstrip()+"\n")
        print(fmt, corner, "10/1 ns worst max slack",
              scenes[corner+"-base"]["max"]["slack_ns"], scenes[corner+"-tight"]["max"]["slack_ns"],
              f"ns, {len(bad)} negative pairs, both coverage faults detected")
    if not failures:
        raise ValueError("no register-to-register violation after the timing edit")
    key = mapper + "-base"
    rejected = check_rejection((folder/f"{key}.log").read_text(), scenes[key]["inputs"], mapping["aliases"])
    matrix(dest/"slack_ns.tsv", columns)
    record(dest/"violations.json", failures)
    return dict(scenes=scenes, rejected_reports=rejected)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=ROOT/"target/release/xumi")
    cli.add_argument("--libs", type=Path, required=True, help="three pinned SG13G2 Liberty views")
    cli.add_argument("--out", type=Path, default=ROOT/"target/stage10")
    cli.add_argument("--compare", action="store_true", help="also compare to the archived run")
    args = cli.parse_args()
    compiler = args.compiler.resolve(strict=True)
    abc = shutil.which("yosys-abc")
    if not abc:
        cli.error("yosys-abc must be on PATH")
    tools = dict(compiler=digest(compiler), xumi=version(compiler, "--version"),
                 sta=version("sta", "-version"), yosys=version("yosys", "-V"),
                 abc=digest(Path(abc)), iverilog=version("iverilog", "-V"))
    args.out.mkdir(parents=True, exist_ok=True)
    root = Path(mkdtemp(dir=args.out.resolve(), prefix="run-"))
    print("Raw results", root)
    probe = ROOT/"experiments/sta_probe"
    for name, options in (("demo", [probe/"check.py"]), ("ihp", [probe/"ihp/check.py", args.libs.resolve()])):
        (root/f"{name}.log").write_text(run(root, sys.executable, *options))
    work, target, inputs, metadata = prepare(root/"project", compiler)
    if tools["sta"] != target.toolchain.config["sta_version"]:
        raise ValueError("unsupported OpenSTA report version")
    source = libraries(args.libs.resolve(), target.device.config)
    for p in source.values():
        shutil.copyfile(p, work/p.name)
    views = libraries(work, target.device.config)
    evidence = root/"evidence"
    evidence.mkdir()
    for name in ("base.sdc", "tight.sdc"):
        shutil.copyfile(work/name, evidence/name)
    report = dict(schema=1, stage="L2", interconnect="no extracted parasitics",
                  clock="ideal", inputs=inputs, tools=tools, liberty={k: digest(v) for k, v in views.items()})
    for fmt in FORMATS:
        report[fmt] = verify_design(work, fmt, inputs, views, target, metadata, evidence)
    if digest(compiler) != tools["compiler"]:
        raise ValueError("compiler changed during the run")
    record(evidence/"report.json", report)
    if args.compare:
        compare(evidence)


def compare(evidence):
    """Compiler builds may differ. Require identical output artifacts and STA evidence."""
    archive = Path(__file__).with_name("evidence")

    def inventory(folder):
        return {p.relative_to(folder): digest(p) for p in folder.rglob("*")
                if p.is_file() and p.name != "report.json"}

    if inventory(archive) != inventory(evidence):
        raise ValueError("different mapped netlist, constraints, coverage or paths")
    reports = [json.loads((p/"report.json").read_bytes()) for p in (archive, evidence)]
    for report in reports:
        del report["tools"]["compiler"]
    if reports[0] != reports[1]:
        raise ValueError("different inputs, tools or OpenSTA observations")
    print("Archived evidence reproduced")


if __name__ == "__main__":
    main()
