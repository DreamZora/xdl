"""Check the reported endpoint set against all mapped synchronous registers."""
from hashlib import sha256
import json

from . import BASE, HERE, LATENCY, PLANS, SAMPLES, SOURCES, stimulus
from ..rtl_map.audit import require
from ..stage7d.measure import digest
from ..stage51timing.__main__ import CLOCK, EDGE


def timing(report, registers, constants):
    pins = report["routed_register_inputs"]
    source, sink, reset, timed = set(), set(), set(), set()
    for line in report["detailed_net_timings"]:
        for pin in line["endpoints"]:
            events = (line["event"], pin["event"])
            if events == (EDGE, EDGE):
                require(pin["port"] in {"I0", "I1", "I2", "I3"}, "not a data pin")
                timed.add((pin["cell"], pin["port"]))
            elif events == (EDGE, "<async>"):
                require(pin["port"] == "D_OUT_0", "unexpected output")
                sink.add(line["driver"])
            elif events == ("<async>", EDGE):
                (reset if pin["port"] == "SR" else source).add(pin["cell"])
            else:
                raise ValueError(f"unexpected events {events}")
    require(set(pins) == reset and len(reset) == registers and len(source) == len(sink) == 16, "register count mismatch")
    require(set(constants.values()) <= {"0", "1"}, "not a constant")
    external = source | constants.keys()
    require(external <= reset and len(external) == 16+len(constants), "unexpected input or constant")
    actual = {(cell, port) for cell in reset-external for port in pins[cell]}
    require(timed == actual, "missing or extra data pin")
    require(all(pins[cell] == ["I0"] for cell in external), "unexpected external pins")
    covered = {cell for cell, _ in timed}
    require(covered == reset-external and sink <= covered, "incomplete register coverage")
    require(set(report["fmax"]) == {CLOCK}, "missing or extra clock")
    freq = report["fmax"][CLOCK]
    require(freq["constraint"] == 50, "changed clock target")
    path, = [p["path"] for p in report["critical_paths"] if p["from"] == p["to"] == EDGE]
    start, end = path[0]["from"]["cell"], path[-1]["to"]["cell"]
    require(start in reset and end in covered and (end, path[-1]["to"]["port"]) in timed,
            "critical path outside reported endpoints")
    require(path[0]["type"] == "clk-to-q" and path[-1]["type"] == "setup", "missing path boundary")
    delay = sum(round(s["delay"]*1000) for s in path)
    route = sum(round(s["delay"]*1000) for s in path if s["type"] == "routing")
    mhz = freq["achieved"]
    require(abs(delay - 1e6/mhz) < 1, "frequency disagrees with path")
    return dict(start=start, end=end, delay_ps=delay, routing_ps=route,
                slack_ps=20000-delay, achieved_mhz=round(mhz, 5), status="pass" if delay <= 20000 else "fail",
                reset=len(reset), inputs=len(source), outputs=len(sink), timed_registers=len(covered),
                timed_pins=len(timed))


def inventory():
    return {**{k: digest(p) for k, p in SOURCES.items()},
            "bench": digest(HERE/"bench.sv"), "baseline": digest(BASE)}


def verify(data, evidence):
    old = json.loads(BASE.read_bytes())
    require(data["files"] == inventory(), "stale inputs")
    require(data["target_mhz"] == old["target_mhz"] == 50 and data["seed"] == old["seed"] == 41
            and data["device"] == old["device"] == "UP5K-SG48", "changed target")
    for k in ("model", "chipdb", "yosys", "yosys-abc", "nextpnr-ice40", "iverilog", "vvp"):
        require(data["tools"][k] == old["tools"][k], f"changed {k}")
    require(data["latency"] == LATENCY and set(data["cases"]) == set(evidence) == set(PLANS), "missing runs")
    vectors = {m: sha256(stimulus(m).encode()).hexdigest() for m in (1, 2)}
    for key, (name, mode, fmt) in PLANS.items():
        row = data["cases"][key]
        report = evidence[key]
        require(row["vectors"] == vectors[mode] and row["samples"] == SAMPLES, "incomplete replay")
        require(row["unconstrained_io"] == ["rst", "a", "b", "result"], "changed interface budget")
        require(row["timing"] == timing(report, row["mapped"]["SB_DFFSR"], row["constant_data"]),
                "changed timing summary")
        used = {k: v["used"] for k, v in report["utilization"].items() if v["used"]}
        require(row["used"] == used and not used.get("ICESTORM_DSP") and used["SB_IO"] == 34,
                "unexpected packing")
        require(set(row["mapped"]) <= {"SB_LUT4", "SB_CARRY", "SB_DFFSR"}, "unexpected primitive")
        # The three first-attempt violations remain part of the regression.
        target = "pass" if name == "rows" or (mode == 1 and fmt == "rtlil") else "fail"
        require(row["timing"]["status"] == target, "changed timing verdict")
