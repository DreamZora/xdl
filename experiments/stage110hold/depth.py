"""Measure the full registered ring path at a common pre-ABC mapping point."""
import json
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory

from experiments.stage33b.__main__ import run
from .fixtures import HOLD_WIDTHS

HERE = Path(__file__).resolve().parent
LIB = HERE.parent / "stage110/coding/lib"


def measure(work, compiler, name, width):
    extra = ["--library-root", LIB] if name == "coding" else []
    run(work, compiler, HERE / "ring" / f"{name}.xum", *extra, "-P", f"W={width}",
        "--emit", "sv", "--no-source-comments", "-o", "design.sv")
    log = run(work, "yosys", "-p",
              "read_verilog -sv design.sv; hierarchy -check -top ring; proc; flatten; "
              "synth -flatten -noabc; check -assert; write_json result.json; ltp -noff")
    length, = re.findall(r"Longest topological path in ring \(length=(\d+)\):", log)
    module = json.loads((work / "result.json").read_text())["modules"]["ring"]
    cells = [i["type"] for i in module["cells"].values() if i["type"] != "$scopeinfo"]
    ff = sum("DFF" in c for c in cells)
    return dict(ff=ff, logic=len(cells)-ff, length=int(length))


def main(compiler):
    with TemporaryDirectory() as tmp:
        return {arm: {w: measure(Path(tmp), compiler, arm, w) for w in HOLD_WIDTHS}
                for arm in ("inline", "serial", "coding")}


if __name__ == "__main__":
    print(json.dumps(main(Path(sys.argv[1]).resolve(strict=True)), indent=2, sort_keys=True))
