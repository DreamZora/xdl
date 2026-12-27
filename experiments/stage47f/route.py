"""Route the two delay channels on HX1K and check all interstage captures."""
from collections import Counter
import json
from pathlib import Path
import re

from ..stage11.audit import NET
from ..stage11.delay import arcs, maximum
from ..stage33b.__main__ import digest, run
from ..stage33b.audit import coverage, declarations, require
from ..stage36a.audit import elaborated
from ..stage39hold.paths import support

PINS = Path(__file__).resolve().parents[1]/"stage39b/pins.pcf"


def pinout():
    labels = ["clk", "rst"]
    for bus, n in (("advance", 2), ("valid", 2), ("words", 16), ("codes", 16),
                   ("mirror", 16), ("preview", 10), ("ready", 2), ("saved", 16)):
        labels.extend(f"{bus}[{i}]" for i in range(n))
    numbers = [s.split()[-1] for s in PINS.read_text().splitlines()[:len(labels)]]
    require(numbers[0] == "21" and len(set(numbers)) == 82, "wrong HX1K socket")
    return dict(zip(labels, numbers, strict=True))


def route(work, read, base, model, replay):
    script = read+"; synth_ice40 -top Twin -device hx -json hx.json; check -assert; write_verilog -noattr hx.v"
    run(work, "yosys", "-qp", script, log="hx.err")
    cells = json.loads((work/"hx.json").read_bytes())["modules"]["Twin"]["cells"]
    mapped = coverage(cells, model.read_text())
    trace = replay("hx.v", model=model)
    require(elaborated(work/"sim") == dict(mapped, Twin=1, bench=1), "primitive coverage")
    pins = pinout()
    (work/"pins.pcf").write_text("".join(f"set_io {n} {p}\n" for n, p in pins.items()))
    run(work, *base, "--pcf", "pins.pcf", "--json", "hx.json", "--seed", "41",
        "--placer", "heap", "--router", "router1", "--freq", "25", "--report", "timing.json",
        "--sdf", "delay.sdf", "--detailed-timing-report", "--write", "routed.json",
        "--asc", "pins.asc", log="route.log")
    design = json.loads((work/"routed.json").read_bytes())["modules"]["top"]
    placed = design["cells"]
    packed = Counter(c["type"] for c in placed.values())
    report = json.loads((work/"timing.json").read_bytes())
    usage = {k: v["used"] for k, v in report["utilization"].items() if v["used"]}
    require(packed == usage and packed["SB_IO"] == 82 and
            set(packed) <= {"SB_IO", "SB_GB", "ICESTORM_LC"}, "unexpected packed resources")
    run(work, "icepack", "pins.asc", "pins.bin")
    run(work, "iceunpack", "pins.bin", "decoded.asc")
    run(work, "icepack", "decoded.asc", "again.bin")
    require(digest(work/"pins.bin") == digest(work/"again.bin"), "bitstream round trip")
    raw = run(work, "icebox_vlog", "-D", "-d", "tq144", "-l", "-n", "Chip", "decoded.asc",
              log="decode.log")
    require(not (work/"decode.log").read_text(), "decoder diagnostics")
    sites = {c["attributes"]["NEXTPNR_BEL"] for c in placed.values()
             if c["parameters"].get("DFF_ENABLE") == "1"}
    actual = {f"X{x}/Y{y}/lc{i}" for x, y, i in
              re.findall(r"/\* FF\s+(\d+)\s+(\d+)\s+([0-9]) \*/ always", raw)}
    require(len(sites) == 36 and actual == sites, "wrong FF sites")
    observed = re.findall(r"\b(input|output) pin_(\d+)", raw)
    directions = {p: "input" if i < 22 else "output" for i, p in enumerate(pins.values())}
    require(len(observed) == 82 and {p: d for d, p in observed} == directions, "decoded pin mismatch")
    (work/"chip.v").write_text(declarations(raw))
    ties = ", ".join(f".pin_{p}({n})" for n, p in pins.items())
    socket = (work/"bench.sv").read_text().replace("Twin dut (.*);", f"Chip dut ({ties});")
    (work/"socket.sv").write_text(socket)
    decoded = replay("chip.v", bench="socket.sv")
    require(trace == decoded, "mapped and decoded traces differ")

    sdf = (work/"delay.sdf").read_text()
    delays, details = timing(design, report, sdf)
    # Retain fmax and every timing arc but one endpoint in the negative test.
    edge = "posedge "+NET
    entry = next(row for row in report["detailed_net_timings"] if row["event"] == edge and
                 any(ep["event"] == edge for ep in row["endpoints"]))
    entry["endpoints"] = [ep for ep in entry["endpoints"] if ep["event"] != edge]
    try:
        timing(design, report, sdf)
    except ValueError as error:
        require(str(error).startswith("missing or inconsistent path to "), str(error))
        omitted = str(error).split()[-1]
    else:
        raise ValueError("missing data path was accepted")
    return dict(mapped=mapped, packed=dict(packed), mapped_trace=trace, decoded_trace=decoded,
                period_ps=max(delays.values()), endpoints_ps=delays, detail_ps=details,
                missing_rejected=omitted, bitstream=digest(work/"pins.bin"),
                pcf=digest(work/"pins.pcf"), model=digest(model))


def timing(design, report, sdf):
    """Use physical output connectivity to identify endpoints, independent of FF names."""
    cells = design["cells"]
    regs = {c["connections"]["O"][0]: n for n, c in cells.items()
            if c["parameters"].get("DFF_ENABLE") == "1"}
    clk = design["netnames"][NET]["bits"]
    require(len(regs) == 36 and all(cells[n]["connections"]["CLK"] == clk and
            cells[n]["parameters"]["NEG_CLK"] == cells[n]["parameters"]["ASYNC_SR"] == "0"
            for n in regs.values()), "unexpected state or clock")
    logic = {c["connections"]["O"][0]: c for c in cells.values() if c["type"] == "ICESTORM_LC"}

    def output(name):
        value, = cells[name+"$sb_io"]["connections"]["D_OUT_0"]
        return value

    # Each stored byte is qualified by its own channel's valid flag.
    sinks = {}
    for lane in range(2):
        key = f"ready[{lane}]"
        valid = output(key)
        sinks[key] = regs[valid]
        for index in range(8*lane, 8*lane+8):
            key = f"saved[{index}]"
            value = output(key)
            operands = set(support(logic[value]).values())
            require(value not in regs and valid in operands and len(operands) == 2,
                    "missing lane-local valid qualification")
            data, = operands-{valid}
            sinks[key] = regs[data]

    # Check each routed data endpoint independently in the detailed report and SDF.
    edge = "posedge "+NET
    detailed = {}
    for net in report["detailed_net_timings"]:
        for ep in net["endpoints"]:
            if ep["event"] == net["event"] == edge:
                pin = ep["cell"]+"/"+ep["port"]
                require(pin not in detailed, "duplicate interstage endpoint")
                detailed[pin] = (net["driver"]+"/"+net["port"], round(1000*ep["delay"][1]))
    graph, launch, setup = arcs(sdf)
    starts, delays, details = set(), {}, {}
    for label, sink in sinks.items():
        (port, q), = support(cells[sink]).items()
        start = regs[q]
        starts.add(start)
        pin = sink+"/"+port
        (src, wire, kind, _), = graph[pin]
        require(src == start+"/O" and kind == "INTERCONNECT", "unexpected interstage wiring")
        delay = launch[src][0]+wire+setup[pin][0]
        require(pin in detailed and detailed[pin][0] == src and detailed[pin][1] > 0,
                f"missing or inconsistent path to {label}")
        delays[label] = delay
        # The detailed timing field differs from the register path in the
        # critical report. Keep it separately. SDF includes both Tco and setup.
        details[label] = detailed[pin][1]
    require(len(starts) == len(set(sinks.values())) == len(detailed) == 18 and
            starts | set(sinks.values()) == set(regs.values()), "incomplete delay channels")
    critical, = [p["path"] for p in report["critical_paths"] if p["from"] == p["to"] == edge]
    end = critical[-1]["to"]
    worst = maximum(sdf, cells, end["cell"]+"/"+end["port"])
    for step, (pin, _, ps, _) in zip(critical, worst["path"], strict=True):
        require(step["to"]["cell"]+"/"+step["to"]["port"] == pin
                and round(1000*step["delay"]) == ps, "critical arc mismatch")
    clocks = report["fmax"]
    require(set(clocks) == {NET} and clocks[NET]["achieved"] >= clocks[NET]["constraint"] == 25
            and worst["register_driven_pins"] == 18 and
            worst["delay_ps"] == max(delays.values()) == round(1e6/clocks[NET]["achieved"]),
            "clock or critical path mismatch")
    return delays, details
