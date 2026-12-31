"""Isolate the control area delta by replacing only the signed zero comparison."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.evidence_output import new_report
from .check import HERE, PROBE, FORMATS, MEASURE, run, equal, save, shared


def measure(work, w):
    old = (HERE / "typed/Control.xum").read_text()
    compare = "scaled.result > 0"
    sign_test = "!bit_at(scaled.result, W + 1) & (scaled.result != 0)"
    equal(old.count(compare), 1, "single selected expression")
    top = work / "Control.xum"
    top.write_text(old.replace(compare, sign_test))
    cmd = [PROBE, top, "--lib", HERE / "typed/multiply.xum", "-P", f"W={w}"]
    # A product can only reach a subset of these bit patterns. Prove both
    # forms equal for *every* 2-state word of that width before counting cells.
    proof = work / "Compare.xum"
    proof.write_text(f"""module Compare(in p: sint[{w+2}], out diff: bit) {{
    drive diff = (p > 0) != (!bit_at(p, {w+1}) & (p != 0))
}}
""")
    cells = {}
    for fmt, suffix in FORMATS.items():
        reader = {"v": "read_verilog", "sv": "read_verilog -sv"}.get(fmt, "read_rtlil")
        repeat = "compare" + suffix
        (work / repeat).write_text(run(work, PROBE, proof, "--emit", fmt))
        run(work, "yosys", "-qp", f"{reader} {repeat}; prep -top Compare; sat -verify -prove diff 0")
        design = "dut" + suffix
        (work / design).write_text(run(work, *cmd, "--emit", fmt))
        run(work, "yosys", "-qp", f"{reader} {design}; synth -top Control -flatten -noabc; "
            "check -assert; scc -expect 0; write_json net.json")
        modules = json.loads((work / "net.json").read_text())["modules"]
        counts = shared.leaves(modules, "Control")
        counts.pop("$scopeinfo", None)
        cells[fmt] = sum(counts.values())
    return dict(width=w, proofs=len(cells), explicit_zero=cells)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--record", type=new_report, metavar="NEW_FILE")
    args = parser.parse_args()
    points = json.loads((MEASURE / "hardware.json").read_text())["control"]
    with TemporaryDirectory() as tmp:
        save([measure(Path(tmp), p["params"]["W"]) for p in points], "cost.json", args.record)
