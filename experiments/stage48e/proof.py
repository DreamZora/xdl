"""Prove every output of each combinational pair on all defined input words."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from ..rtl_map.audit import require
from ..stage5.runner import edit
from ..stage7a.runner import check_ports
from ..stage7d.measure import digest, version
from ..syntax.verify_rtl import ROOT, run
from . import cases
from .narrow import reduce_width
from .runner import HERE, LIB


def emit(work, compiler, case, text, tag):
    source = work / (case.name + ".xum")
    source.write_text(text)
    params = [arg for k, v in case.params.items() for arg in ("-P", f"{k}={v}")]
    output = work / (tag + ".sv")
    output.write_text(run(work, compiler, source.name, *params, "--emit", "sv"))
    return dict(source=digest(source), sv=digest(output))


def prove(work, case, fault):
    # There are no constraints on distance or payload in either positive proof.
    # The negative control uses the top bit of a 129-bit distance.
    name = "amount" if case.name == "XRotate" else "offset"
    flags = "-verify"
    k = case.params["K"]
    if fault:
        flags = (f"-falsify -set in_{name} {k}'b1{'0' * (k-1)} "
                 "-show gold_valid -show gate_valid")
    log = run(work, "yosys", "-Q", "-p",
              f"read_verilog -sv base.sv; rename {case.name} original; "
              f"read_verilog -sv candidate.sv; proc; check -assert; write_json modules.json; "
              f"miter -equiv -flatten -make_outputs original {case.name} pair; "
              "hierarchy -check -top pair; check -assert; opt; scc -expect 0; "
              f"sat -set-def-inputs {flags} -prove trigger 0", timeout=60)
    modules = json.loads((work/"modules.json").read_bytes())["modules"]
    require(set(modules) == {"original", case.name}, "unexpected module set")
    for module in modules.values():
        check_ports(module, case.inputs, case.outputs)
        require(not any("dff" in c["type"] or "latch" in c["type"]
                        for c in module["cells"].values()), "state in combinational proof")
    if fault:
        require("SAT proof finished - model found: FAIL!" in log, "missed invalid index")
        for port, want in (("gold_valid", 0), ("gate_valid", 1)):
            require(re.search(rf"\\{port}\s+{want}\s+{want}\s+{want}\s*$", log, re.M), log[-1600:])
        return dict(status="counterexample", inputs={name: 1 << (k-1)}, gold_valid=0, gate_valid=1)
    require("SAT proof finished - no model found: SUCCESS!" in log, "inconclusive SAT result")
    return dict(status="equivalent")


def check(compiler, case):
    text = (LIB.parent/(case.name+".xum")).read_text()
    rotate = case.name == "XRotate"
    with TemporaryDirectory(prefix="words-proof-") as temp:
        work = Path(temp)
        result = dict(inputs=case.inputs, outputs=case.outputs,
                      base=emit(work, compiler, case, text, "base"))
        for tag in ("narrow", "upper", "fault"):
            if tag == "fault" and case.params["K"] != 129:
                continue
            source = reduce_width(text, rotate, tag == "upper")
            if tag == "fault":
                source = edit(source, "let ok = " + ("amount" if rotate else "offset") + " <=",
                              "let ok = distance <=")
            record = emit(work, compiler, case, source, "candidate")
            record.update(prove(work, case, tag == "fault"))
            result[tag] = record
        print(case.key, {k: v["status"] for k, v in result.items() if "status" in v}, flush=True)
        return case.key, result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=ROOT/"target/release/xumi")
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--json", type=Path)
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    exe = args.compiler.resolve(strict=True)
    report = dict(compiler=digest(exe), yosys=version("yosys", "-V"))
    group = [case for case in cases() if case.name in ("XWindow", "XRotate")]
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        report["cases"] = dict(pool.map(lambda case: check(exe, case), group))
    require(digest(exe) == report["compiler"], "compiler changed")
    if args.json:
        args.json.write_text(json.dumps(report, indent=2, sort_keys=True)+"\n")
    if args.compare:
        prior = json.loads((HERE/"proof.json").read_bytes())
        require(dict(prior, compiler=report["compiler"]) == report, "proof evidence changed")


if __name__ == "__main__":
    main()
