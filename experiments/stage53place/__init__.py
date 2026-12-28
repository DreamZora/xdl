"""Soft 8x8 products. Keep the stage 51 source, clock and boundary registers."""
from pathlib import Path

HERE = Path(__file__).resolve().parent
SOURCE = HERE.parent / "stage51timing/Product.xdl"
MODES = {"umul": 1, "smul": 2}
TEMPERATURE = {"umul": 200, "smul": 150}
# The first ten seeds were visible during exploration. Use the same settings
# and the sites of seed 41 for a separate, previously unseen group.
SEARCH = tuple(range(41, 51))
HELD = tuple(range(71, 76))
SEEDS = SEARCH + HELD


def script(op, strategy):
    signed = op == "smul"
    prepare = ""
    options = ""
    if strategy == "abc":
        options = " -noabc9"
    elif strategy == "builtin":
        prepare = "booth; "
        options = " -abc2"
    elif strategy == "mapped":
        tree = "-D SIGNED_TREE " if signed else ""
        prepare = f"techmap {tree}-map map.v; select -assert-none t:$mul; "
        options = "" if signed else " -abc2"
    elif strategy != "baseline":
        raise ValueError(strategy)
    return ("read_rtlil dut.il; " + prepare + "synth_ice40 -device u -top Product" + options +
            "; check -assert; scc -expect 0; write_json net.json; write_verilog -noattr net.v")
