"""Run the complete pipeline matrix using the stage 30c constraints and mapping."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from itertools import product
from pathlib import Path
import shutil
from tempfile import mkdtemp

from experiments.stage30c import WIDTHS, FORMATS
from experiments.stage30c.measure import analyze
from xumi_tools.project import digest, encoded
from xumi_tools.timing import LIBRARIES, TYPICAL, opensta, require
from . import CONFIGS, HERE, latency
from .measure import REFERENCE, export, load, run, synth
from .replay import replay


def negative(work, limits, physical, support, aliases, inputs):
    a, b = physical[support.index(("entry[0]", "p1_0[0]"))]
    cut = f"set_false_path -from [get_cells {a.partition('/')[0]}] -to [get_pins {b}]\n"
    token, program = opensta.program("Probe", limits, physical, [inputs, TYPICAL, cut])
    (work/"cut.tcl").write_text(program)
    (work/"cut.sdc").write_text(limits.sdc + cut)
    (work/"design.sdc").write_text(limits.sdc + cut)
    try:
        log = run(work, "sta", "-no_init", "-no_splash", "-exit", "cut.tcl")
    finally:
        (work/"design.sdc").write_text(limits.sdc)
    (work/"cut.log").write_text(log)
    require(log.count("MISSING") == 2, "E_FAULT", (a, b))
    try:
        opensta.parse(log, token, TYPICAL, limits, aliases, physical)
    except ValueError as exc:
        require(str(exc).startswith("E_COVERAGE:") and f"{a} -> {b}" in str(exc), "E_FAULT", exc)
        return dict(missing=2, diagnostic=str(exc))
    raise ValueError("accepted missing setup and hold pair")


def measure(work, compiler, models, ref, width, fmt, radix, fused):
    work.mkdir()
    meta, limits = export(work, compiler, width, radix, fused, fmt)
    (work/"map.lib").write_bytes(models[TYPICAL])
    generic, mapped, physical, support, aliases = synth(work, width, radix, fused, meta, limits)
    delay = latency(width, radix, fused)
    tests = replay(work, compiler, width, radix, fused, delay, fmt)
    names = ("Probe.xum", "Early.xum", "probe.xumt", "design.il", "design.sdc", "generic.ys",
             "map.ys", "mapped.v", "bench.sv", "check.v", "reference.v", "vectors.txt")
    hashes = {name: digest(work/name) for name in names}
    for name in ("probe.xumt", "design.sdc", "generic.ys", "map.ys", "vectors.txt"):
        require(hashes[name] == ref["sha256"][name], "E_DRIFT", name)
    inputs = dict(width=width, fmt=fmt, radix=radix, fused=fused, latency=delay, sha256=hashes)
    views = {}
    for corner, lib in models.items():
        (work/"view.lib").write_bytes(lib)
        views[corner] = analyze(work, corner, limits, physical, support, aliases, inputs, False)
    (work/"view.lib").write_bytes(models[TYPICAL])
    cut = negative(work, limits, physical, support, aliases, inputs)
    return dict(**inputs, **tests, generic=generic, mapped=mapped, pairs=len(physical),
                views=views, cut=cut)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--liberty", type=Path, required=True)
    parser.add_argument("--jobs", type=int, default=2)
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    directory = Path("target/stage35b")
    directory.mkdir(parents=True, exist_ok=True)
    directory = Path(mkdtemp(dir=directory, prefix="run-")).resolve()
    print(directory, flush=True)
    compiler = args.compiler.resolve(strict=True)
    base = REFERENCE/"report.json"
    reference = load(base)
    refs = {(r["width"], r["fmt"]): r for r in reference["rows"] if r["name"] == "tree"}
    tools = {}
    for name, flag in (("xumi", "--version"), ("yosys", "-V"), ("yosys-abc", None),
                       ("sta", "-version"), ("iverilog", "-V"), ("vvp", "-V")):
        binary = compiler if name == "xumi" else shutil.which(name)
        require(binary, "E_TOOL", name)
        version = run(directory, binary, flag).splitlines()[0] if flag else None
        tools[name] = dict(sha256=digest(Path(binary)), version=version)
    require(tools["sta"]["version"] == "2.0.17", "E_TOOL", tools["sta"])
    print("different builds from stage 30c:", [k for k, v in tools.items() if v != reference["tools"][k]])
    models = {}
    for corner, expected in LIBRARIES.items():
        data = (args.liberty/f"sg13g2_stdcell_{corner}.lib").read_bytes()
        require(sha256(data).hexdigest() == expected, "E_CORNER", corner)
        models[corner] = data

    def worker(case):
        width, fmt, (radix, fused) = case
        label = f"{width}-{fmt}-{radix}" + ("-fused" if fused else "")
        path = directory/label
        row = measure(path, compiler, models, refs[width, fmt], width, fmt, radix, fused)
        (path/"row.json").write_bytes(encoded(row))
        print(label, [v["max"]["slack_ns"] for v in row["views"].values()], flush=True)
        return row

    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        rows = list(pool.map(worker, product(WIDTHS, FORMATS, CONFIGS)))
    require(digest(compiler) == tools["xumi"]["sha256"], "E_DRIFT", "compiler changed during run")
    report = dict(format="xumi-stage35b-v1", libraries=LIBRARIES, tools=tools, baseline=digest(base), rows=rows)
    (directory/"report.json").write_bytes(encoded(report))
    if args.compare:
        archive = load(HERE/"report.json")
        print("different builds from archive:", [k for k, v in tools.items() if v != archive["tools"][k]])
        require(dict(report, tools=archive["tools"]) == archive, "E_DRIFT", f"report differs at {directory}")


if __name__ == "__main__":
    main()
