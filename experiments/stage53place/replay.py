"""Replay unique packed circuits. Do not infer I/O delay from untimed simulation."""
from ..rtl_map.audit import require
from ..stage7d.measure import digest
from . import MODES
from ..stage53logic import COUNT, stimulus
from ..stage53logic.replay import BENCH
from ..syntax.verify_rtl import run, ToolFailure


def packed(work, model, op):
    # Spell out the same five pins so both dialects read one unchanged bench.
    text = BENCH.read_text()
    require(text.count("dut(.*)") == 1, "unrecognized bench")
    pins = "dut(.clk(clk), .rst(rst), .a(a), .b(b), .result(result))"
    (work/"tb.v").write_text(text.replace("dut(.*)", pins))
    (work/"vectors.hex").write_text(stimulus(MODES[op]))

    def simulate(dialect):
        warnings = run(work, "iverilog", dialect, "-DNO_ICE40_DEFAULT_ASSIGNMENTS", "-s", "bench",
                       "-P", f"bench.COUNT={COUNT}", "-o", "packed", model, "routed.v", "tb.v")
        require(warnings.strip().endswith("output port result is coerced to inout."), "unexpected pin model")
        return run(work, "vvp", "packed", timeout=180).strip()

    require(simulate("-g2005") == f"PASS {COUNT}", "short packed replay")
    # Keep the actual failure of the SystemVerilog cold-start control. No
    # added reset or forced transitions before checking the first output.
    first = "after edge 1 expected=0000 result=xxxx"
    try:
        simulate("-g2012")
    except ToolFailure as exc:
        require(exc.tool == "vvp" and exc.code == 1 and first in str(exc), "unexpected cold-start failure")
    else:
        raise ValueError("recheck initial SB_IO behavior for this tool version")
    return dict(op=op, verilog_2005=COUNT, systemverilog_2012_first_error=first,
                vectors=digest(work/"vectors.hex"), bench=digest(work/"tb.v"))
