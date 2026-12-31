"""64e-specific oracle for physical RAM wiring and delay coverage."""
from collections import Counter
from decimal import Decimal
from hashlib import sha256
import json

from extensions.ice40.ram import paths
from xumi_tools.coverage import require
from ..stage66route import PERIODS

PERIODS_PS = {k: v*1000 for k, v in PERIODS.items()}


def _one(rows):
    row, = rows
    return row


def _prior(rows, launch):
    # The 64e mapper uses a separate DFF with just I0 for each staged bit.
    cell, pin = launch.split("/")
    require(pin == "O", f"unexpected launch {launch}")
    return _one(r for r in rows if r["end"] == cell + "/I0")


def inventory(module, result, model):
    rows, summary = result["paths"], result["summary"]
    require(summary["by_kind"] == dict(internal=181, cross=2, input=117, output=84)
            and len({(p["start"], p["end"]) for p in rows}) == len(rows) == 384
            and summary["wires"] == 426 and summary["ends"] == 229, "wrong inventory")
    require(Counter((r["clock"], r["delay_ps"]) for r in result["clocks"].values())
            == {("tx_clk", 1625): 8, ("rx_clk", 1625): 59}, "wrong clock distribution")
    require({(p["launch"], p["capture"]) for p in rows if p["kind"] == "cross"}
            == {("rx_clk", "tx_clk"), ("tx_clk", "rx_clk")}, "missing crossing")
    for p in rows:
        ps = sum(delay for _, delay in p["steps"])
        require(p["setup_ps"] == p["sdf_cq_ps"] + ps + p["sdf_check_ps"]
                and Decimal(p["model_ps"]) == Decimal(p["model_cq_ps"]) + ps + Decimal(p["model_check_ps"])
                and p["steps"][-1][0] == p["end"] and p["hold_slack_ps"] is None, p)
        if p["kind"] == "internal":
            require(Decimal(p["slack_ps"]) == PERIODS_PS[p["launch"]] - Decimal(p["model_ps"]), p)
        else:
            require(p["slack_ps"] is None, p)

    ram = model["instance"] + "/"
    constants = result["constants"]
    require(len(constants) == 3 and {(c["end"][len(ram):], c["drive"]) for c in constants
            if c["end"].startswith(ram)} == {("RE", 1), ("WE", 1)}, "wrong static enables")
    ins = [p for p in rows if p["end"].startswith(ram)]
    outs = [p for p in rows if p["start"].startswith(ram)]
    feed = {p["end"][len(ram):]: p for p in ins}
    read = {p["start"][len(ram):]: p for p in outs}
    require(len(ins) == 50 and feed.keys() == model["inputs"].keys() - {"RE", "WE"}
            and len(outs) == 16 and read.keys() == model["outputs"].keys(), "RAM coverage")
    for pin, p in feed.items():
        item = model["inputs"][pin]
        require(p["capture"] == "rx_clk" and p["capture_pin"] == ram + item["clock"]
                and p["model_check_ps"] == item["setup_ps"][2]
                and p["ram_hold_requirement_ps"] == item["hold_ps"][2], pin)
    require(feed["RCLKE"]["input_port"] == "read_en", "wrong read enable")
    for i in range(8):
        require(feed[f"RADDR_{i}"]["input_port"] == f"address[{i}]", "wrong read address")
        staged = _prior(rows, feed[f"WADDR_{i}"]["start"])
        cursor = _one(p for p in rows if p["output_port"] == f"cursor[{i}]")
        require(staged["start"] == cursor["start"], "staged write address swapped")
    for i in range(16):
        lane = int(f"{i:04b}"[::-1], 2)
        staged = _prior(rows, feed[f"WDATA_{i}"]["start"])
        require(staged["input_port"] == f"sample[{lane}]", "staged write data swapped")
        p = read[f"RDATA_{i}"]
        require(p["output_port"] == f"observed[{lane}]" and p["launch_pin"] == ram + "RCLK"
                and p["model_cq_ps"] == model["outputs"][f"RDATA_{i}"]["clk_to_q_ps"][2],
                "read data swapped")
        mask = feed[f"MASK_{i}"]
        inv, out, _ = mask["steps"]
        require(mask["start"] == feed["WCLKE"]["start"] and inv[0].endswith("/I3")
                and out[0] == inv[0].split("/")[0] + "/O"
                and module["cells"][inv[0].split("/")[0]]["parameters"]["LUT_INIT"] == "0000000011111111"
                and mask["ram_hold_requirement_ps"] == "0", "mask inversion or hold changed")
    maxima = {}
    for name in ("RADDR", "RCLKE", "WADDR", "WCLKE", "WDATA", "MASK", "RDATA"):
        group = [r for pin, r in (read | feed).items() if pin.split("_")[0] == name]
        worst = max(group, key=lambda r: Decimal(r["model_ps"]))
        maxima[name] = dict(pairs=len(group), end=worst["end"], start=worst["start"],
                            sdf_ps=worst["setup_ps"], model_ps=worst["model_ps"],
                            slack_ps=worst["slack_ps"])
    return dict(summary=summary, ram_maxima=maxima, paths_sha256=sha256(
        json.dumps(result, sort_keys=True, separators=(",", ":")).encode()).hexdigest())
