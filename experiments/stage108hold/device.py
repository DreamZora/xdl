"""Map the very same SV to HX8K gates and check cost after LUT packing."""

import json
import os
from pathlib import Path

from experiments.stage78lang import require
from experiments.stage94.check import leaves, run


def mapped(work, job):
    share = (Path(os.environ.get("XUMI_ICE_ROOT", "/usr")) / "share").resolve()
    model = share / "yosys/ice40/cells_sim.v"
    run(work, "yosys", "-qp",
        f"read_verilog -sv dut.sv; synth_ice40 -device hx -top {job.top} -json ice.json; "
        "check -assert; write_verilog -noattr ice.v")
    cells = leaves(json.loads((work / "ice.json").read_text())["modules"], job.top)
    cells.pop("$scopeinfo", None)
    run(work, "iverilog", "-g2005", "-DNO_ICE40_DEFAULT_ASSIGNMENTS", "-s", "bench",
        "-o", "ice.vvp", "ice.v", model, "bench.v")
    trace = run(work, "vvp", "ice.vvp").splitlines()
    for event, ((_, expected), actual) in enumerate(zip(job.rows, trace, strict=True), 1):
        require(actual.split() == list(expected.values()), (job.name, event, expected, actual))

    launcher = []
    if share != Path("/usr/share"):
        launcher = ["bwrap", "--ro-bind", "/", "/", "--bind", work, work,
                    "--ro-bind", share, "/usr/share"]
    run(work, *launcher, "nextpnr-ice40", "--hx8k", "--package", "ct256", "--threads", "1",
        "--seed", "41", "--freq", "50", "--timing-allow-fail", "--json", "ice.json",
        "--report", "route.json")
    routed = json.loads((work / "route.json").read_text())
    freq, = routed["fmax"].values()
    clock_path, = [p for p in routed["critical_paths"] if p["from"] == p["to"]
                   and p["from"].startswith("posedge ")]
    period = sum(arc["delay"] for arc in clock_path["path"])
    require(freq["constraint"] == 50 and abs(period - 1000/freq["achieved"]) < 0.01, freq)
    return dict(cells=cells, events=len(trace), packed_lc=routed["utilization"]["ICESTORM_LC"]["used"],
                setup_ns=round(period, 3))
