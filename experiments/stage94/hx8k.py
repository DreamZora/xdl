"""Use a common iCE40 HX8K CT256 mapping and fixed placement seeds."""

import json
import os
import re
from pathlib import Path

from .check import leaves, run
from .spec import ports

SEEDS = (1, 7, 41)
MHZ = 50


def device(work, key, steps):
    share = Path(os.environ.get("XUMI_ICE_ROOT", "/usr"), "share").resolve()
    model = share / "yosys/ice40/cells_sim.v"
    launcher = []
    if share != Path("/usr/share"):
        launcher = ["bwrap", "--ro-bind", "/", "/", "--bind", work, work,
                    "--ro-bind", share, "/usr/share"]
    run(work, "yosys", "-qp", "read_verilog -sv dut.sv; synth_ice40 -top Trial -device hx "
        "-json ice.json; check -assert; write_verilog -noattr ice.v")
    cells = leaves(json.loads((work / "ice.json").read_text())["modules"], "Trial")
    cells.pop("$scopeinfo", None)
    # No I/O cell transformation at this point; verify the mapped gates, then route.
    run(work, "iverilog", "-g2005", "-DNO_ICE40_DEFAULT_ASSIGNMENTS", "-s", "testbench",
        "-o", "ice.vvp", "ice.v", model, "tb.sv")
    if f"PASS {key} {steps}" not in run(work, "vvp", "ice.vvp"):
        raise RuntimeError(f"{key}: incomplete cell-model simulation")
    pins = sum(sum(group.values()) for group in ports(key))
    result = {"cells": cells, "mapped_steps": steps, "pins": pins, "routes": {}}
    for seed in SEEDS:
        argv = [*launcher, "nextpnr-ice40", "--hx8k", "--package", "ct256", "--threads", "1",
                "--seed", str(seed), "--freq", str(MHZ), "--timing-allow-fail", "--json",
                "ice.json", "--report", "route.json"]
        try:
            run(work, *argv)
        except RuntimeError as error:
            if (pins > 256 and re.search(rf"SB_IO:\s+{pins}/\s+256", str(error))
                    and "Unable to find a placement location" in str(error)):
                result["routes"][seed] = {"capacity": "SB_IO"}
                continue
            raise
        report = json.loads((work / "route.json").read_text())
        clocks, io = {}, {}
        for path in report["critical_paths"]:
            delay = sum(arc["delay"] for arc in path["path"])
            if "<async>" in (path["from"], path["to"]):
                io[f"{path['from']} → {path['to']}"] = round(delay, 3)
            if path["from"] != path["to"] or not path["from"].startswith("posedge "):
                continue
            clock = path["from"].split(" ", 1)[1]
            timing = report["fmax"][clock]
            if timing["constraint"] != MHZ or abs(delay - 1000/timing["achieved"]) > .01:
                raise ValueError(f"{key}/{clock}: critical path and estimate disagree")
            clocks[clock] = {"mhz": round(timing["achieved"], 3), "period_ns": round(delay, 3),
                             "slack_ns": round(1000/MHZ-delay, 3)}
        if clocks.keys() != report["fmax"].keys():
            raise ValueError(f"{key}: missing same-clock path")
        result["routes"][seed] = {"logic_cells": report["utilization"]["ICESTORM_LC"]["used"],
                                  "clocks": clocks, "async_ns": io}
    return result
