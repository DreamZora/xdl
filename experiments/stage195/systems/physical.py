"""Independent iCE40/GateMate image replay precedes receipt and graph inspection."""
from fractions import Fraction
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from experiments.evidence_output import save_report
from experiments.stage175.native.verify import require
from .oracle import bench

FAULT = {"toll": "cycle=5 clk=1 want=11010 got=11001",
         "alarm": "cycle=2 clk=1 want=10101 got=01101"}


def replay(part, row, top, events):
    reject = FAULT[top] if row.name == "fault" else None
    out = row / "replay"
    # No producer metadata is transferred to the decoders.
    with TemporaryDirectory() as tmp:
        base = Path(tmp)
        image = shutil.copyfile(row / "chip/image.bit", base / "image.bit")
        pins = shutil.copyfile(row / "input/pins.json", base / "pins.json")
        script = base / "bench.v"
        save_report(script, bench(top, events))
        if part == "hx8k":
            from experiments.stage175.native.verify import command, decode

            out.mkdir()
            mapping = json.loads(pins.read_bytes())["pins"]
            result = decode(out, image, part, "ct256", mapping, top, {"ready", "pending", "tag", "total"})
            require(len(result["dff"]) == 4 and result["clock_pads"] == [mapping["clk"]], result)
            shutil.copyfile(script, out / "bench.v")
            command(out, "iverilog", "-g2005", "-DNO_ICE40_DEFAULT_ASSIGNMENTS",
                    "-s", "bench", "-o", "sim.vvp", "chip.v", "bench.v", "cells_sim.v")
            log = command(out, "vvp", "-N", "sim.vvp", fail=bool(reject))
            save_report(out / "replay.log", log)
        else:
            from experiments.stage181.native.check import decode

            result = decode(image, pins, top, script, out, reject=reject)
            require(result["clock"] == "clk" and result["counts"]["dff"] == 4, result)
            log = result["log"]
    if reject:
        require(reject in log and "PASS " not in log, log)
    else:
        expected = f"PASS cycles={len(events)} total={events[-1]['after'][-1]}"
        require(log.splitlines().count(expected) == 1, log)
    return result


def audit(data, row, seed, top, events):
    part = data.name.split("-")[0]
    result = replay(part, row, top, events)
    chip = row / "chip"
    pins = row / "input/pins.json"
    if part == "hx8k":
        from experiments.stage175.native.layout import audit
        graph = audit(data, chip, part, "ct256", json.loads(pins.read_bytes())["pins"], seed, result)
    else:
        from experiments.stage181.native.check import audit
        graph = audit(data, chip / "image.bit", pins, seed, result)
    report = json.loads((chip / "report.json").read_bytes())
    analysis = report["timing_analysis"]
    require(report["timing"] == analysis["signoff"] == "not_verified" and
            analysis["hold"] == analysis["clock_skew"] == "not_run", report["timing"])
    margins = [Fraction(p["slack_ps"]) for p in analysis["paths"] if p["slack_ps"] is not None]
    cells = graph["resources"]
    return dict(graph=graph, logic_sites=cells["lut"] + cells["dff"],
                logic_capacity=7680 if part == "hx8k" else 20480,
                coverage=analysis["coverage"], signoff="not_verified",
                worst_known_ideal_setup_ps=str(min(margins)) if margins else None,
                rejected_first=FAULT[top] if row.name == "fault" else None)
