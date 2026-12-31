"""Audit all real 64e paths and run one-change counterexamples on each seed."""
import argparse
from copy import deepcopy
from decimal import Decimal
import json
from pathlib import Path
import re

from extensions.ice40.ram import arcs, paths
from xumi_tools.coverage import require
from ..stage66route import SEEDS
from . import PERIODS_PS, inventory

ARCHIVE = Path(__file__).with_name("results.json")


def rejected(call, reason):
    try:
        call()
    except ValueError as error:
        require(reason in str(error), (reason, error))
        return
    raise AssertionError(f"accepted corruption, expected {reason}")


def probes(module, sdf, report, model, result):
    def analyze(text, periods=PERIODS_PS):
        return paths.analyze(module, text, periods, model)

    rows = sdf.splitlines(keepends=True)
    missing = {
        "address_wire": (" history.0.0_RAM/RADDR_1 ", "wire endpoints differ"),
        "carry_delay": ("IOPATH CIN COUT", "missing pin, arc"),
        "global_delay": ("IOPATH USER_SIGNAL_TO_GLOBAL_BUFFER", "missing pin, arc"),
        "ff_setup": ("SETUPHOLD (negedge CEN)", "missing pin, arc"),
    }
    for pattern, reason in missing.values():
        line = next(x for x in rows if pattern in x)
        rejected(lambda: analyze(sdf.replace(line, "", 1)), reason)
    line = next(x for x in rows if " history.0.0_RAM/RADDR_1 " in x)
    swap = line.replace(r"address\[1\]", r"address\[2\]")
    rejected(lambda: analyze(sdf.replace(line, swap)), "wire driver mismatch")
    rejected(lambda: analyze(sdf.replace(line, line*2)), "duplicate")
    # Both transition triplets and the wire count remain consistent.
    fast = re.sub(r"\d+:\d+:\d+", "1:1:1", line)
    changed = analyze(sdf.replace(line, fast))
    rejected(lambda: paths.verify_report(changed, report), "detailed maximum arrivals differ")
    line = next(x for x in rows if " history.0.0_RAM/WCLK " in x)
    rejected(lambda: analyze(sdf.replace(line, line.replace("308", "309"))), "unbalanced model")
    rejected(lambda: analyze(sdf, {"tx_clk": 10000}), "invalid clock driver")
    line = next(x for x in rows if "(IOPATH CLK O " in x)
    rejected(lambda: analyze(sdf.replace(line, line.replace("540", "539", 1))), "asymmetric delay")
    # Alter both data edges or both transitions together. Merely comparing
    # rise and fall, or checking the count of rows, would accept these.
    rejected(lambda: analyze(sdf.replace("(468:468:468)", "(469:469:469)", 2)), "unexpected setup")
    rejected(lambda: analyze(sdf.replace("(617:617:617)", "(616:616:616)", 2)), "unexpected cell delay")
    absent = [p for p in report["critical_paths"] if not (p["from"].startswith("posedge tx_clk")
              and p["to"].startswith("posedge rx_clk"))]
    rejected(lambda: paths.verify_report(result, report | {"critical_paths": absent}), "missing critical")
    damaged = deepcopy(result)
    for p in damaged["paths"]:
        if p["end"].endswith(("/WDATA_7", "/WDATA_8")):
            p["start"] = next(r["start"] for r in result["paths"] if
                              r["end"].endswith("/WDATA_8" if p["end"].endswith("_7") else "/WDATA_7"))
    rejected(lambda: inventory(module, damaged, model), "staged write data swapped")

    # Change only the requested budget. Each corner has an interval where
    # nextpnr's 100 ps check hides a negative RAM setup estimate.
    sink = model["instance"] + "/WCLKE"
    w = next(r for r in result["paths"] if r["end"] == sink)
    budget = w["setup_ps"] + 1
    tight = analyze(sdf, PERIODS_PS | {"rx_clk": budget})
    check = next(r for r in tight["paths"] if r["end"] == sink)
    require(Decimal(check["slack_ps"]) == Decimal("-165.511")
            and budget - check["setup_ps"] == 1, "missed negative margin")
    return dict(rejected=sorted([*missing, "wire_swap", "wire_duplicate", "wire_delay",
                "clock_skew", "clock_missing", "asymmetric", "lc_setup", "gb_delay",
                "crossing", "staged_data_swap"]),
                wclke_probe=dict(period_ps=budget, sdf_slack_ps=1, model_slack_ps=check["slack_ps"]))


def check(routes, library):
    records = {}
    for seed in SEEDS:
        folder = routes / f"seed{seed}"
        module = json.loads((folder / "routed.json").read_text())["modules"]["top"]
        report = json.loads((folder / "report.json").read_text())
        sdf = (folder / "design.sdf").read_text()
        model = arcs.verify(module, sdf, library)
        result = paths.analyze(module, sdf, PERIODS_PS, model)
        records[str(seed)] = dict(**inventory(module, result, model),
                                  matched=paths.verify_report(result, report),
                                  **probes(module, sdf, report, model, result))
    return records


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--routes", type=Path, required=True)
    parser.add_argument("--library", type=Path, required=True)
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    result = check(args.routes, args.library)
    if args.compare:
        require(result == json.loads(ARCHIVE.read_text()), "different path evidence")
        print("66b: 3 routes, 1152 dynamic pairs, 744 detailed arrivals, 42 rejected mutations")
    else:
        print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
