"""Check the integer-ps transition at every internal HX1K RAM write pin."""
import argparse
import csv
from decimal import Decimal
import json
from math import ceil
from pathlib import Path
import sys

from experiments.stage66paths import PERIODS_PS
from experiments.stage66route import SEEDS
from extensions.ice40.ram import arcs, paths
from xumi_tools.coverage import require


# Independent of the timing adapter: maxima in the SB_RAM40_4K SETUP rows
# of timings_hx1k.txt, posedge WCLK, for either data transition.
CHECKS = {
    "WADDR": (8, Decimal("224.431")),
    "WDATA": (16, Decimal("161.31")),
    "WCLKE": (1, Decimal("266.511")),
    "MASK": (16, Decimal("273.525")),
}


def write_rows(report, prefix):
    rows = [p for p in report["paths"] if p["end"].startswith(prefix)]
    pins = {p["end"].removeprefix(prefix): p for p in rows}
    require(len(rows) == len(pins) == 50, "expected one path per dynamic RAM input")
    for pin in ["RCLKE", *(f"RADDR_{i}" for i in range(8))]:
        entry = pins.pop(pin)
        require(entry["kind"] == "input" and entry["capture_pin"] == prefix + "RCLK"
                and entry["slack_ps"] is None, f"{pin}: read timing needs an external budget")
    return pins


def sweep(folder, library):
    top = json.loads((folder / "routed.json").read_bytes())["modules"]["top"]
    sdf = (folder / "design.sdf").read_text()
    model = arcs.verify(top, sdf, library)
    prefix = model["instance"] + "/"
    nominal = paths.analyze(top, sdf, PERIODS_PS, model)
    require(all(nominal["clocks"][prefix + pin]["clock"] == "rx_clk" for pin in ("RCLK", "WCLK")),
            "wrong RAM clock")
    require([(r["end"], r["drive"]) for r in nominal["constants"] if r["end"].startswith(prefix)]
            == [(prefix + "RE", 1), (prefix + "WE", 1)], "unexpected static enable")
    pins = write_rows(nominal, prefix)
    paths_at = {}
    for group, (width, check) in CHECKS.items():
        for i in range(width):
            pin = group if width == 1 else f"{group}_{i}"
            row = pins[pin]
            require(row["launch"] == row["capture"] == "rx_clk" and row["kind"] == "internal"
                    and row["capture_pin"] == prefix + "WCLK" and row["sdf_cq_ps"] == 540
                    and row["sdf_check_ps"] == 100, f"wrong {pin} clock, register or check")
            arrival = 540 + sum(delay for _, delay in row["steps"])
            raw = arrival + 100
            required = arrival + check
            boundary = ceil(required)
            require(row["setup_ps"] == raw and Decimal(row["model_ps"]) == required,
                    f"{pin}: wrong raw or adjusted period")
            slacks = []
            for ps in (raw + 1, boundary - 1, boundary):
                if ps not in paths_at:
                    data = paths.analyze(top, sdf, dict(PERIODS_PS, rx_clk=ps), model)
                    paths_at[ps] = write_rows(data, prefix)
                current = paths_at[ps][pin]
                slack = Decimal(current["slack_ps"])
                require(current["start"] == row["start"] and current["hold_slack_ps"] is None
                        and slack == ps - required and (slack < 0) == (ps < boundary),
                        f"{pin} at {ps} ps: wrong slack {slack}")
                slacks.append(slack)
            yield [pin, row["start"], raw, required, boundary, *slacks]


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("routes", type=Path)
    cli.add_argument("library", type=Path)
    args = cli.parse_args()
    output = csv.writer(sys.stdout, lineterminator="\n")
    output.writerow(["seed", "pin", "launch", "sdf_ps", "table_ps", "ceil_ps",
                     "at_sdf_plus_1_ps", "at_ceil_minus_1_ps", "at_ceil_ps"])
    for seed in SEEDS:
        for row in sweep(args.routes / f"seed{seed}", args.library):
            output.writerow([seed, *row])


if __name__ == "__main__":
    main()
