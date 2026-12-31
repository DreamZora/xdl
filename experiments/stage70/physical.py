"""Device-specific write-pin monitors and directed wiring faults for experiment 70."""
from pathlib import Path
import re

from xumi_tools.coverage import require
from xumi_tools.project.manifest import digest, encoded
from ..stage36a.oracle import FULL, image
from ..stage60ram.__main__ import run
from ..stage66replay import packed
from . import HERE, INPUT, observe


def faulted(source, name):
    """Modify only physical RAM input connections. Preserve all forwarding logic."""
    if name == "normal":
        return source
    pins = dict(re.findall(r"^    \.(MASK|WADDR|WDATA|WCLKE)\((.+)\),$", source, re.M))
    require(len(pins) == 4 and source.count("SB_RAM40_4K #(") == 1, "different hard block")
    if name == "swap":
        mask = pins["MASK"]
        changed = {"MASK": "{"+mask+"[15:2], "+mask+"[0], "+mask+"[1]}"}
    else:
        controls = dict(MASK="inhibit", WADDR="address", WDATA="data", WCLKE="permit")
        changed = {k: f"tb.inject ? tb.{v} : {pins[k]}" for k, v in controls.items()}
    for key, value in changed.items():
        marker = f".{key}({pins[key]})"
        require(source.count(marker) == 1, "ambiguous RAM connection")
        source = source.replace(marker, f".{key}({value})")
    return source


def drive(workload, name):
    """Supply a test-only write mux. All ordinary stimulus bits remain unchanged."""
    walk = next(i for i, v in enumerate(workload) if v[0] == "walk")
    all_masked = next(i for i, v in enumerate(workload) if v[0] == "all_masked")
    prior = next(i for i, v in enumerate(workload) if v[0] == "pre_reset")
    force = {}
    if name in ("late", "repeat"):
        pins = workload[walk][1]
        force[walk+2] = (pins["waddr"], pins["wdata"], pins["mask"])
        if name == "late":
            force[walk+1] = (0, 0, 0)
    elif name == "zero":
        pins = workload[all_masked][1]
        force[all_masked+1] = (pins["waddr"], pins["wdata"], 8)
    elif name == "drop":
        force[prior+1] = (0, 0, 0)
    elif name == "same_value":
        force[1] = (0, image()[0], 2)
    for i, (_, pins, _, _) in enumerate(workload):
        address, data, mask = force.get(i, (0, 0, 0))
        controls = [int(i in force), int(bool(mask)), address, packed(data), FULL ^ packed(mask)]
        values = [pins[key] for key in INPUT] + controls
        yield " ".join(format(v, "x") for v in values)+"\n"


def simulate(work, workload, calendar, accepted, model, name):
    folder = work/name
    folder.mkdir()
    source = (work/"mapped/mapped.v").read_text()
    (folder/"ram.v").write_text(faulted(source, name))
    (folder/"drive.txt").write_text("".join(drive(workload, name)))
    run(folder, "iverilog", "-g2012", "-DNO_ICE40_DEFAULT_ASSIGNMENTS", "-s", "tb",
        "-o", "sim", model, "ram.v", HERE/"monitor.sv")
    trace = run(folder, "vvp", "sim")
    (folder/"trace.txt").write_text(trace)
    result, updates = observe(workload, trace.splitlines(), calendar, accepted, name)
    (folder/"writes.json").write_bytes(encoded(updates))
    result["files"] = {k: digest(folder/k) for k in ("ram.v", "drive.txt", "trace.txt", "writes.json")}
    return result
