"""Check output and next-state equivalence of the two SV projects."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from xumi_tools.resources.synthesis import mapped_counts
from ..stage7a.runner import invoke, success
from ..syntax.verify_rtl import run
from . import check
from .models import LEAVES, SPEC, digest, prepare


def expose(work, command, top):
    """Cut exactly the IR register bank at Q and D. Preserve every other SV driver."""
    ir = json.loads(success(invoke(work, command, "--emit", "ir")))["definitions"]
    sites = {"": top, **{site+".": call["definition"] for site, call in ir[top]["instances"].items()}}
    regs = {prefix + name: signal["width"] for prefix, module in sites.items()
            for name, signal in ir[module]["signals"].items() if signal["role"] == "register"}
    sv = success(invoke(work, command, "--emit", "sv"))
    (work / "dut.sv").write_text(sv)
    run(work, "yosys", "-q", "-p", f"read_verilog -sv dut.sv; hierarchy -check -top {top}; "
        "proc; flatten; check -assert; write_json flat.json")
    data = json.loads((work / "flat.json").read_text())
    module = data["modules"][top]
    ports, cells = module["ports"], module["cells"]
    for name, width in regs.items():
        bits = module["netnames"][name]["bits"]
        key, = [k for k, c in cells.items() if c["type"] == "$dff" and c["connections"]["Q"] == bits]
        ff = cells.pop(key)
        pins = ff["connections"]
        check.require(len(bits) == width and len(pins["D"]) == width and
                      int(ff["parameters"]["CLK_POLARITY"], 2) == 1 and
                      pins["CLK"] == ports["clk"]["bits"], f"changed clock or type at {name}")
        for suffix, direction in (("Q", "input"), ("D", "output")):
            port = f"state${name.replace('.', '$')}${suffix}"
            check.require(port not in ports and port not in module["netnames"], port)
            ports[port] = dict(direction=direction, bits=pins[suffix])
    check.require(not any("dff" in c["type"] or "latch" in c["type"] for c in cells.values()),
                  "remaining state in cut design")
    (work / "cut.json").write_text(json.dumps(data))
    return dict(sv=digest(sv.encode()), registers=regs)


def compare(work, top, bad):
    flag = "-falsify" if bad else "-verify"
    text = run(work, "yosys", "-p", f"read_json ../explicit/cut.json; rename {top} original; "
               f"read_json cut.json; miter -equiv -flatten original {top} pair; "
               "hierarchy -check -top pair; check -assert; opt; techmap; opt; abc -g simple; opt; "
               f"sat {flag} -prove trigger 0 -set-def-inputs", timeout=120)
    expected = "model found: FAIL!" if bad else "no model found: SUCCESS!"
    check.require("SAT proof finished - " + expected in text, "unconfirmed SAT status")
    return "counterexample" if bad else "equivalent"


def resources(work, key):
    result = {}
    for name in LEAVES[key]:
        if name == "Cordic":
            continue
        run(work, "yosys", "-q", "-p", f"read_verilog -sv dut.sv; hierarchy -check -top {name}; "
            f"synth -top {name} -flatten -noabc; check -assert; write_json part.json")
        cells = json.loads((work / "part.json").read_text())["modules"][name]["cells"]
        counts = mapped_counts(cells, {"state_bits": 0})
        check.require(not counts["flops"] and not counts["latches"], "unexpected storage")
        result[name] = {k: counts[k] for k in ("comb_cells", "comb_levels")}
    return result


def collect(root, compiler):
    result = dict(compiler=digest(compiler.read_bytes()))
    for key in SPEC:
        top = next(iter(SPEC[key].GRAPH))
        folder = root / key
        folder.mkdir()
        group = result[key] = {}
        for variant in check.VARIANTS[key]:
            for bad in (False, True):
                name = variant + ("-bad" if bad else "")
                work = folder / name
                cmd = prepare(work, compiler, key, variant, bad)
                row = group[name] = expose(work, cmd, top)
                if not bad:
                    row["isolated"] = resources(work, key)
                if name != "explicit":
                    check.require(row.pop("registers") == group["explicit"]["registers"],
                                  "changed state identity")
                    row["relation"] = compare(work, top, bad)
                print(key, name, row.get("relation", "reference"), flush=True)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        report = collect(Path(tmp), args.compiler.resolve())
    if args.json:
        args.json.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    else:
        check.require(report == check.load("proof"), "proof changed")


if __name__ == "__main__":
    main()
