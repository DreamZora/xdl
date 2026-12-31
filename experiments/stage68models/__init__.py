"""Audit the remaining 66 timing assumptions without asserting physical closure."""
from collections import Counter
from decimal import Decimal
from pathlib import Path
import re

from extensions.ice40.ram import arcs
from xumi_tools.coverage import require
from xumi_tools.project.manifest import digest
from .sources import SPEC

HERE = Path(__file__).resolve().parent
ARCHIVE = HERE/"results.json"
GAPS = ["interconnect_min", "actual_skew", "io_conditions", "cell_control", "ram_mask_hold", "cross_domain"]


def local_model(library):
    require(library.is_file(), "missing HX1K library")
    require(digest(library) == arcs.DATABASE, "wrong HX1K library")
    sections = {}
    for line in library.read_text().splitlines():
        if not line.strip():
            continue
        op, *parts = line.split()
        if op == "CELL":
            cell, = parts
            sections[cell] = []
        else:
            sections[cell].append([op, *parts])

    def rows(cell, op, a, b):
        return [[value.split(":") for value in row[3:]]
                for row in sections[cell] if row[:3] == [op, a, b]]

    def pair(cell, a, b):
        result, = rows(cell, "IOPATH", a, b)
        require(len(result) == 2 and all(len(v) == 3 for v in result), f"unknown arc {cell}")
        return result

    controls = {}
    for pin, name in (("SR", "sr"), ("CEN", "ce")):
        controls[pin] = {}
        for edge in ("posedge", "negedge"):
            checks = {}
            for op in ("SETUP", "HOLD"):
                (values,), = rows("LogicCell40", op, f"{edge}:{name}", "posedge:clk")
                checks[op] = values
            controls[pin][edge] = checks
    # Keep distinct high/low transitions, multiple enables, signed hold times and zeros.
    muxes = ("InMux", "LocalMux", "CEMux", "Sp12to4", "IoSpan4Mux",
             "Span4Mux_h4", "Span4Mux_v4", "Span12Mux_h12", "Span12Mux_v12")
    return dict(mux_ps={key: pair(key, "I", "O") for key in muxes}
                | {"LUT3toO": pair("LogicCell40", "in3", "lcout")},
                control_ps=controls, clk_q_ps=pair("LogicCell40", "posedge:clk", "lcout"),
                clock_ps=dict(gb=pair("ICE_GB", "USERSIGNALTOGLOBALBUFFER", "GLOBALBUFFEROUTPUT"),
                              mux=pair("ClkMux", "I", "O")),
                io_ps=dict(in_pad=pair("IO_PAD", "PACKAGEPIN", "DOUT"),
                           in_pre=pair("PRE_IO", "PADIN", "DIN0"),
                           out_pre=pair("PRE_IO", "DOUT0", "PADOUT"),
                           out_pad=pair("IO_PAD", "DIN", "PACKAGEPIN"),
                           enable=rows("IO_PAD", "IOPATH", "OE", "PACKAGEPIN")))


def physical(module, sdf):
    config = module["settings"]
    require(config["arch.type"] == "hx1k" and config["arch.package"] == "tq144", "wrong target")
    cells = module["cells"]
    modes = Counter()
    control = Counter()
    for cell in cells.values():
        params = cell["parameters"]
        if cell["type"] == "SB_IO":
            modes[int(params["PIN_TYPE"], 2)] += 1
        if cell["type"] == "ICESTORM_LC" and params["DFF_ENABLE"] == "1":
            require(params["ASYNC_SR"] == "0", "asynchronous control")
            control.update(pin for pin in ("SR", "CEN") if cell["connections"][pin])
    require(modes == {1: 31, 25: 34}, "wrong unregistered IO modes")
    require(control == dict(SR=23, CEN=36), "wrong control pins")
    # Probe the actual clock routing into the GBs, not just the clock names.
    for clock in ("tx_clk", "rx_clk"):
        net = clock+"$SB_IO_IN"
        driver = module["netnames"][net]
        gb = cells["$gbuf_"+net+"_$glb_clk"]
        require(gb["type"] == "SB_GB" and gb["connections"]["USER_SIGNAL_TO_GLOBAL_BUFFER"]
                == driver["bits"] == cells[clock+"$sb_io"]["connections"]["D_IN_0"],
                "global buffer source")
        route = driver["attributes"]["ROUTING"].split(";")
        require(len(route) == 12 and route[-3].endswith("/fabout")
                and route[-2].endswith(".fabout"), "clock route changed")
    # nextpnr's SDF has one collapsed number for each interconnect.
    wires = [line.split() for line in sdf.splitlines() if line.strip().startswith("(INTERCONNECT ")]
    for parts in wires:
        delays = [x.strip("()") for x in parts[3:]]
        require(len(delays) == 2 and delays[0] == delays[1]
                and re.fullmatch(r"(\d+):\1:\1", delays[0]), "unverified minimum wire delay")
    require(len(wires) == 426, "missing wire")
    return dict(input_pads=modes[1], output_pads=modes[25], controls=dict(control),
                single_delay_wires=len(wires), independent_wire_minima=0, fabric_clock_inputs=2)


def margins(clock, period, rows, skew):
    """Sensitivity to a common-clock adverse skew allowance, applied exactly once."""
    selected = [r for r in rows if r["kind"] == "internal" and r["launch"] == clock]
    require(selected and all(r["capture"] == clock for r in selected), "not a same-clock group")
    ps = [period - Decimal(r["model_ps"]) for r in selected]
    require(all(Decimal(r["slack_ps"]) == slack for r, slack in zip(selected, ps)), "wrong period")
    require(all(r["end"].endswith("/CEN") for r, v in zip(selected, ps) if v == min(ps)),
            "unexpected critical endpoint")
    return dict(period_ps=period, pairs=len(ps), nominal_ps=str(min(ps)),
                with_skew_ps=str(min(ps)-skew), negative=sum(value < skew for value in ps),
                frequency_in_range=period*SPEC["max_mhz"] >= 10**6,
                nominal_pulse_in_range=period >= 2*SPEC["min_pulse_ps"])


def assess(result, ram, model, periods):
    rows = result["paths"]
    require(all(r["hold_slack_ps"] is None for r in rows), "unsupported hold slack")
    require(Counter((p["kind"], p["end"].split("/")[-1]) for p in rows if p["control_estimate"])
            == {("input", "SR"): 23, ("input", "CEN"): 54, ("internal", "CEN"): 42},
            "wrong control paths")
    require(all(r["sdf_check_ps"] == 100 for r in rows if r["control_estimate"]), "wrong control default")
    for path in result["clocks"].values():
        require([delay for _, delay in path["steps"]] == [700, 617, 308], "wrong clock delay")
    require(len(result["clocks"]) == 67, "clock coverage")
    require(set(ram["zero_hold"]) == {f"MASK_{i}" for i in range(16)}, "wrong zero holds")
    # A requirement on a hypothetical lower bound, never a measured hold path.
    q = min(Decimal(triple[0]) for triple in model["clk_q_ps"])
    skew = SPEC["max_skew_ps"]
    group = {}
    for r in rows:
        if r["kind"] != "internal" or not r["end"].startswith(ram["instance"]+"/"):
            continue
        pin = r["end"].split("/")[-1]
        if pin in ram["zero_hold"]:
            continue
        hold = Decimal(ram["inputs"][pin]["hold_ps"][-1])
        require(hold > 0 and r["sdf_cq_ps"] == 540 and r["launch"] == "rx_clk", "wrong RAM feed")
        group[pin] = str(skew + hold - q)
    require(len(group) == 25, "missing write requirement")
    required = dict(Counter(group.values()))
    clocks = {clk: margins(clk, period, rows, skew) for clk, period in periods.items()}
    violated = any(c["negative"] or not c["frequency_in_range"] or not c["nominal_pulse_in_range"]
                   for c in clocks.values())
    return dict(clocks=clocks, status="violated" if violated else "incomplete",
                conditional_write_min_ps=required, gaps=GAPS, hold_slack_ps=None, io_slack_ps=None)
