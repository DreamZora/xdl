"""Run the complete matrix with fresh external processes, preserving raw evidence."""

import argparse
import csv
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
import shutil
from tempfile import mkdtemp

from xumi_tools.project import digest, encoded
from xumi_tools.timing import LIBRARIES, TYPICAL, require
from . import FORMATS, HERE, IMPLEMENTATIONS, WIDTHS, pairs
from .measure import measure, run


def compare_setup(directory, name, width, fmt, corner):
    """Compare register-to-register setup checks on identical logical pairs."""
    expected = {(a, b) for a, b in pairs(width) if a.startswith("entry[")}

    def read(impl):
        path = directory / f"{impl}-{width}-{fmt}" / (corner+".tsv")
        with path.open() as stream:
            rows = [r for r in csv.DictReader(stream, delimiter="\t")
                    if r["mode"] == "max" and r["start"].startswith("entry[")]
        values = {(r["start"], r["end"]): Decimal(r["slack_ns"]) for r in rows}
        require(len(rows) == len(expected) and values.keys() == expected, "E_SUPPORT", path)
        return values

    reference, candidate = read("original"), read(name)
    changes = [candidate[p]-reference[p] for p in expected]
    return dict(improved=sum(d > 0 for d in changes), unchanged=changes.count(0),
                regressed=sum(d < 0 for d in changes))


def critical_paths(directory, report):
    """Retain the worst typical 65-bit word-level setup reports verbatim."""
    blocks = []
    for section in ("rows", "observed"):
        for row in report[section]:
            if (row["width"], row["fmt"]) != (65, "rtlil"):
                continue
            label = ("observe-" if section == "observed" else "") + row["name"] + "-65-rtlil"
            log = (directory/label/(TYPICAL+".log")).read_text()
            slack = row["views"][TYPICAL]["max"]["slack_ns"]
            for block in log.split("\nCHECK ")[1:]:
                if block.splitlines()[0].endswith(" max") and f" {slack}   slack (" in block:
                    blocks.append(label+"\nCHECK "+block.partition("\nDONE ")[0].rstrip())
                    break
            else:
                raise ValueError(f"missing worst path: {label}")
    return "\n\n".join(blocks)+"\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--liberty", type=Path, required=True)
    parser.add_argument("--jobs", type=int, default=2)
    parser.add_argument("--compare", action="store_true", help="verify against the recorded matrix")
    args = parser.parse_args()
    parent = Path("target/stage30c")
    parent.mkdir(parents=True, exist_ok=True)
    directory = Path(mkdtemp(dir=parent, prefix="run-")).resolve()
    print(directory, flush=True)
    compiler = args.compiler.resolve(strict=True)
    tools = {}
    for name, flag in (("xumi", "--version"), ("yosys", "-V"), ("yosys-abc", None),
                       ("sta", "-version"), ("iverilog", "-V"), ("vvp", "-V")):
        binary = compiler if name == "xumi" else shutil.which(name)
        require(binary, "E_TOOL", name)
        version = run(directory, binary, flag).splitlines()[0] if flag else None
        tools[name] = dict(sha256=digest(Path(binary)), version=version)
    require(tools["sta"]["version"] == "2.0.17", "E_TOOL", tools["sta"])
    models = {}
    for corner, expected in LIBRARIES.items():
        data = (args.liberty/f"sg13g2_stdcell_{corner}.lib").read_bytes()
        require(sha256(data).hexdigest() == expected, "E_CORNER", corner)
        models[corner] = data

    def process(case):
        name, width, fmt, observe = case
        label = ("observe-" if observe else "") + f"{name}-{width}-{fmt}"
        row = measure(directory/label, compiler, models, *case)
        (directory/label/"row.json").write_bytes(encoded(row))
        print(label, [view["max"]["slack_ns"] for view in row["views"].values()], flush=True)
        return row

    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        rows = list(pool.map(process, product(IMPLEMENTATIONS, WIDTHS, FORMATS, [False])))
        observed = list(pool.map(process, product(IMPLEMENTATIONS, [65], ["rtlil"], [True])))
    for row in rows:
        if row["name"] != "original":
            for corner, view in row["views"].items():
                view["setup_vs_original"] = compare_setup(directory, row["name"], row["width"], row["fmt"], corner)
    report = dict(format="xumi-stage30c-v1", tools=tools, rows=rows, observed=observed)
    (directory/"report.json").write_bytes(encoded(report))
    critical = critical_paths(directory, report)
    (directory/"critical.txt").write_text(critical)
    if args.compare:
        require((HERE/"critical.txt").read_text() == critical, "E_DRIFT", "critical paths differ")
        recorded = json.loads((HERE/"report.json").read_bytes())
        for key in ("format", "rows", "observed"):
            require(recorded[key] == report[key], "E_DRIFT", f"{key}: resource, coverage, delay or input mismatch")
        print("different tool builds:", [k for k in tools if tools[k] != recorded["tools"][k]])


if __name__ == "__main__":
    main()
