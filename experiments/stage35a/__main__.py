"""Compare same-latency priority structures and mapping recipes in separate processes."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from itertools import product
import json
from pathlib import Path
import shutil
from tempfile import mkdtemp

from xumi_tools.project import digest, encoded
from xumi_tools.timing import LIBRARIES, require
from ..stage30c import FORMATS, WIDTHS
from ..stage30c.measure import load, measure, run
from . import DESIGNS, DRIVE, HERE, PROFILES, script, source

SCAN = HERE.parent/"stage30b/reference.v"
BASE = HERE.parent/"stage30c/report.json"


def prove(work, width, fault):
    # Two arbitrary flops on each side. After two transitions both values
    # refer to the first unconstrained request. Control pins are checked by STA.
    commands = ("read_verilog cells.v mapped.v reference.v check.v; "
                f"chparam -set W {width} -set CORRUPT {int(fault)} Check; "
                "hierarchy -check -top Check; proc; flatten; opt; check -assert; "
                "sat -seq 3 -prove-skip 2 -prove mismatch 0 -show-inputs -timeout 45 Check")
    output = run(work, "yosys", "-Q", "-T", "-p", commands)
    (work/("fault.log" if fault else "proof.log")).write_text(output)
    result = "model found: FAIL!" if fault else "no model found: SUCCESS!"
    require("SAT proof finished - " + result in output, "E_PROOF", output[-800:])
    return "witness" if fault else "proved"


def check_base(row, archive):
    old, = [r for r in archive if (r["name"], r["width"], r["fmt"])
            == ("tree", row["width"], row["fmt"])]
    for key in ("sha256", "generic", "mapped", "cut", "vectors", "model"):
        require(row[key] == old[key], "E_DRIFT", key)
    for corner in LIBRARIES:
        prior = old["views"][corner].copy()
        prior.pop("setup_vs_original")
        require(row["views"][corner] == prior, "E_DRIFT", corner)


def compare(report, reference):
    require(report["inputs"] == reference["inputs"], "E_INPUT", "changed comparison files")
    require(report["rows"] == reference["rows"], "E_DRIFT", "mapped behavior or timing")
    print("different tool builds:", [k for k in reference["tools"] if
                                     report["tools"][k] != reference["tools"][k]])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--liberty", type=Path, required=True)
    parser.add_argument("--jobs", type=int, default=3)
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    parent = Path("target/stage35a")
    parent.mkdir(parents=True, exist_ok=True)
    root = Path(mkdtemp(prefix="run-", dir=parent)).resolve()
    print(root, flush=True)
    compiler = args.compiler.resolve(strict=True)
    tools = {}
    for name in ("xumi", "sta", "yosys", "yosys-abc", "iverilog", "vvp"):
        tools[name] = digest(compiler if name == "xumi" else Path(shutil.which(name)))
    models = {}
    for corner, expected in LIBRARIES.items():
        lib = args.liberty / f"sg13g2_stdcell_{corner}.lib"
        require(digest(lib) == expected, "E_CORNER", corner)
        models[corner] = lib.read_bytes()
    archive = load(BASE)["rows"]

    def process(case):
        name, width, fmt, profile = case
        work = root/f"{name}-{width}-{fmt}-{profile}"
        row = measure(work, compiler, models, name, width, fmt, False, design=source(name, width),
                      mapping_script=script(profile), abc_constraints=DRIVE if profile != "base" else None)
        if name == "tree" and profile == "base":
            check_base(row, archive)
        shutil.copyfile(SCAN, work/"reference.v")
        shutil.copyfile(HERE/"check.v", work/"check.v")
        row["profile"] = profile
        row["sat"] = prove(work, width, False)
        row["missing_msb"] = prove(work, width, True)
        row["sha256"]["cells.v"] = digest(work/"cells.v")
        (work/"result.json").write_bytes(encoded(row))
        print(work.name, row["mapped"]["area"], *(v["max"]["slack_ns"] for v in row["views"].values()),
              flush=True)
        return row

    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        rows = list(pool.map(process, product(DESIGNS, WIDTHS, FORMATS, PROFILES)))
    inputs = {p.name: digest(p) for p in (BASE, SCAN, HERE/"check.v")}
    report = dict(inputs=inputs, tools=tools, rows=rows)
    (root/"report.json").write_bytes(encoded(report))
    if args.compare:
        compare(report, load(HERE/"report.json"))
    for width in WIDTHS:
        for corner in LIBRARIES:
            candidates = [r for r in rows if r["width"] == width]
            best = max(candidates, key=lambda r: Decimal(r["views"][corner]["max"]["slack_ns"]))
            print("best setup", width, corner, best["name"], best["fmt"], best["profile"],
                  best["views"][corner]["max"]["slack_ns"])


if __name__ == "__main__":
    main()
