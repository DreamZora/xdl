"""Apply the archived HX1K global network conditions to Capture setup paths."""
import argparse
from decimal import Decimal
import gzip
from hashlib import sha256
import json
import sys
from pathlib import Path

from ..stage66route import sdc
from ..stage68models import ARCHIVE, SPEC
from ..stage68models.sources import sources
from . import FAST, HERE, PERIODS, digest, portable, require

OUTPUT = HERE/"global_clocks.json"
EDGE = {"sample_clk": "posedge", "log_clk": "negedge"}


def clock_net(clk):
    return clk+"$SB_IO_IN_$glb_clk"


def check_module(module, clk, sinks):
    """Optional independent check against the original packed JSON, no synthesis."""
    settings = module["settings"]
    require(settings["arch.type"] == "hx1k" and settings["arch.package"] == "tq144", "wrong target")
    cells, nets = module["cells"], module["netnames"]
    src = cells[clk+"$sb_io"]
    gb = cells["$gbuf_"+clock_net(clk)]
    incoming, outgoing = nets[clk+"$SB_IO_IN"], nets[clock_net(clk)]
    require(src["type"] == "SB_IO" and int(src["parameters"]["PIN_TYPE"], 2) == 1
            and src["connections"]["D_IN_0"] == incoming["bits"] ==
            gb["connections"]["USER_SIGNAL_TO_GLOBAL_BUFFER"], "wrong global buffer input")
    require(gb["type"] == "SB_GB" and gb["connections"]["GLOBAL_BUFFER_OUTPUT"] == outgoing["bits"],
            "wrong global buffer output")
    where = gb["attributes"]["NEXTPNR_BEL"]
    feed = incoming["attributes"]["ROUTING"].split(";")
    require(feed[-3] == where[:-2]+"fabout" and feed[-2].endswith(".fabout"), "missing fabric feed")
    driven = {name+"/CLK": cell for name, cell in cells.items()
              if cell["connections"].get("CLK") == outgoing["bits"]}
    require(driven.keys() == sinks and all(
        c["type"] == "ICESTORM_LC" and c["parameters"]["DFF_ENABLE"] == "1"
        and c["parameters"]["NEG_CLK"] == str(int(clk == "log_clk")) for c in driven.values()),
        "wrong clock sink")
    tiles = {cell["attributes"]["NEXTPNR_BEL"].rsplit("/", 1)[0]+"/lutff_global:clk"
             for cell in driven.values()}
    routes = outgoing["attributes"]["ROUTING"].split(";")[::3]
    network, = set(routes) - tiles
    require("/glb_netwk_" in network and set(routes) == tiles | {network}, "incomplete global distribution")
    return where, network


def check_routes(folder, entry, clocks):
    require(digest(folder/"design.sdc") == entry["files"]["design.sdc"]
            and portable(folder/"routed.json") == entry["files"]["routed.json@YOSYS"], "wrong route files")
    module = json.loads((folder/"routed.json").read_bytes())["modules"]["top"]
    actual = [check_module(module, clk, {k for k, route in clocks.items() if route["clock"] == clk})
              for clk in EDGE]
    require(len({bel for bel, _ in actual}) == len({net for _, net in actual}) == 2,
            "expected two different global networks")
    print(folder.parent.name, folder.name, actual, file=sys.stderr)


def check_clock(clocks, clk):
    pins = {pin: r for pin, r in clocks.items() if r["clock"] == clk}
    require(len(pins) == (72 if clk == "sample_clk" else 31), "missing clock pin")
    buf = "$gbuf_"+clock_net(clk)
    feed = {r["steps"][0][1] for r in pins.values()}
    require(len(feed) == 1 and feed <= {700, 1022}, "unexpected input route")
    before, = feed
    for pin, route in pins.items():
        require(route["edge"] == EDGE[clk] and route["start"] == clk+"$sb_io/D_IN_0"
                and route["steps"] == [[buf+"/USER_SIGNAL_TO_GLOBAL_BUFFER", before],
                                       [buf+"/GLOBAL_BUFFER_OUTPUT", 617], [pin, 308]]
                and route["delay_ps"] == before+617+308, "unexpected global clock chain")
    return dict(sinks=len(pins), edge=EDGE[clk], steps_ps=[before, 617, 308])


def margins(rows, period, library=False):
    original, adjusted = [], []
    feedback = 0
    for p in rows:
        raw = "cell_table_ps" if library else "setup_ps"
        field = "cell_table_slack_ps" if library else "slack_ps"
        available = period - Decimal(p[raw])
        require(available == Decimal(p[field]), "setup already adjusted or wrong period")
        same = p["launch_pin"] == p["capture_pin"]
        feedback += int(same)
        original.append(available)
        adjusted.append(available if same else available-SPEC["max_skew_ps"])
    # Stage 68's blanket subtraction gives the same worst case in this fixture.
    require(min(adjusted) == min(original)-SPEC["max_skew_ps"], "worst endpoint changed")
    return dict(pairs=len(rows), feedback=feedback, nominal_ps=str(min(original)),
                with_skew_ps=str(min(adjusted)), negative=sum(m < 0 for m in adjusted))


def assess(doc, periods):
    groups = {clk: [] for clk in EDGE}
    require(len(doc["clocks"]) == 103, "wrong clock count")
    for p in doc["paths"]:
        require(p.get("hold_slack_ps") is None, "unsupported hold result")
        if p["class"] != "internal":
            require(p["slack_ps"] is None and p["cell_table_slack_ps"] is None, "non-setup endpoint")
            continue
        clk = p["launch"]
        require(clk == p["capture"] and p["kind"] == "internal" and not p["end"].endswith("/SR")
                and all(doc["clocks"][p[pin]]["clock"] == clk for pin in ("launch_pin","capture_pin")),
                "wrong setup clocks or asynchronous reset")
        groups[clk].append(p)
    result = {}
    for clk, rows in groups.items():
        period = periods[clk]*1000
        limit = check_clock(doc["clocks"], clk)
        limit.update(period_ps=period, mhz=10**6//period, high_ps=period//2, low_ps=period//2,
                     frequency_in_range=period*SPEC["max_mhz"] >= 10**6,
                     nominal_pulse_in_range=period >= 2*SPEC["min_pulse_ps"],
                     sdf=margins(rows, period), table=None)
        if clk == "sample_clk":
            limit["table"] = margins(rows, period, library=True)
        else:
            require(all(r["cell_table_ps"] is None for r in rows), "unsupported falling table")
        result[clk] = limit
    violated = any(not v["frequency_in_range"] or not v["nominal_pulse_in_range"] or v["sdf"]["negative"]
                   or (v["table"] and v["table"]["negative"]) for v in result.values())
    return dict(status="violated" if violated else "incomplete", clocks=result)


def collect(routes=None):
    source = json.loads(ARCHIVE.read_bytes())
    require(source["spec"] == SPEC and source["sources"]["hx.pdf"] == sources()["hx.pdf"], "changed HX1K source")
    base = json.loads((HERE/"results.json").read_bytes())
    layouts = {}
    for mode, group in base["layouts"].items():
        layouts[mode] = {}
        for label, entry in group.items():
            raw = gzip.decompress((HERE/"evidence"/f"{mode}-{label}-paths.json.gz").read_bytes())
            require(sha256(raw).hexdigest() == entry["timing"]["paths_sha256"], "changed paths")
            doc = json.loads(raw)
            periods = FAST if label == "fast" else PERIODS
            require(sha256(sdc(periods).encode()).hexdigest() == entry["files"]["design.sdc"],
                    "changed primary clocks")
            if routes:
                check_routes(routes/mode/label, entry, doc["clocks"])
            layouts[mode][label] = assess(doc, periods)
    return dict(spec=SPEC, reference=source["sources"]["hx.pdf"], layouts=layouts,
                excluded=["async_sr", "cross", "input", "output", "hold", "recovery_removal"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--routes", type=Path)
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    result = collect(args.routes)
    if args.compare:
        require(result == json.loads(OUTPUT.read_bytes()), "changed global clock estimates")
        print("8 layouts checked, 6 incomplete, 2 violated")
    else:
        print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
