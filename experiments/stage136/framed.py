"""Post-study Xumi comparison: change the Item layout without changing the pins."""
import argparse
import json
import os
from pathlib import Path
import subprocess

from ..stage94.check import run, simulate
from .__main__ import exercise
from .bench import ROOT
from .faults import difference


def reorder(work, version, steps):
    code = (ROOT / "xumi" / version / "Trial.xum").read_text()
    fields = "error: bit, last: bit"
    if code.count(fields) != 1:
        raise ValueError("Item layout changed")
    (work / "reordered.xum").write_text(code.replace(fields, "last: bit, error: bit"))
    compiler = os.environ["XUMI136"]
    proc = subprocess.run([compiler, "reordered.xum", "--events", "events.jsonl"],
                          cwd=work, capture_output=True, text=True, timeout=90)
    run(work, compiler, "reordered.xum", "--emit", "sv", "-o", "reordered.sv")
    run(work, "iverilog", "-g2012", "-s", "Trial", "-tnull", "reordered.sv")
    if version == "after":
        failure = "E_MISMATCH: event 40 signal=error expected=0 actual=1"
        if proc.returncode != 1 or failure not in proc.stderr:
            raise ValueError((proc.returncode, proc.stderr))
        run(work, "iverilog", "-g2012", "-s", "testbench", "-o", "sim", "reordered.sv", "tb.sv")
        first = difference(work)
        if first != (19, "post", "error", 0, 1):
            raise ValueError(first)
        return dict(native=failure, sv=first)
    proc.check_returncode()
    summary = json.loads(proc.stdout.splitlines()[-1])
    if summary != dict(engine="interpreter", events=2*steps, checked=2*steps, status="ok"):
        raise ValueError(summary)
    simulate(work, "reordered.sv", "Trial", steps)
    return dict(native=summary, sv_steps=steps)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--compiler", type=Path, required=True)
    args = parser.parse_args()
    output = args.out.resolve()
    output.mkdir(parents=True)
    os.environ["XUMI136"] = str(args.compiler.resolve(strict=True))
    report = {}
    for version in ("after", "framed"):
        work = output / version
        work.mkdir()
        result = exercise(work, "xumi", version)
        result["reordered"] = reorder(work, version, result["device"]["bitstream_steps"])
        report[version] = result
        print(version, result["synthesis"], result["reordered"])
    (output / "report.json").write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
