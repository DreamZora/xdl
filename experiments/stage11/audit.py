"""Join one physical UART path to Xumi and keep timing coverage explicit."""
from collections import Counter
import re

from .delay import maximum

PINS = {"clk": 21, "rst": 112, "valid_in": 113, "ready_in": 88, "tx": 87,
        **{f"data_in[{i}]": 114+i for i in range(8)}}
NET = "clk$SB_IO_IN_$glb_clk"


def pinout(text):
    found = {}
    for line in text.splitlines():
        op, signal, pin = line.split()
        if op != "set_io" or signal in found or int(pin) in found.values():
            raise ValueError("duplicate or invalid pin")
        found[signal] = int(pin)
    if found != PINS:
        raise ValueError("incorrect or incomplete pin assignment")
    return found


def origin(path, design, mapping, sv, sources):
    cell, port = path.split("/")
    output = design["cells"][cell]["connections"]["O"]
    net, = [n for n, v in design["netnames"].items() if v["bits"] == output]
    match = re.fullmatch(r"([.\w]+)\[(\d+)\]", net)
    if not match:
        raise ValueError(f"no exact register origin for {net}")
    instance, _, signal = (mapping["top"]+"."+match[1]).rpartition(".")
    bit = int(match[2])
    unit = mapping["definitions"][mapping["paths"][instance]]
    reg = unit["signals"][signal]
    span = reg["source"]
    rtl = reg["sv"]
    source = sources[unit["source"]].splitlines()[span["line"]-1]
    code = sv.splitlines()[rtl["line"]-1]
    marker = f"uart.sv:{rtl['line']}.{rtl['column']}-{rtl['line']}.{rtl['end_column']}"
    if (reg["role"] != "reg" or not reg["lsb"] <= bit <= reg["msb"]
            or source[span["column"]-1:span["end_column"]-1] != signal
            or code[rtl["column"]-1:rtl["end_column"]-1] != signal
            or marker not in design["netnames"][net]["attributes"]["src"].split("|")):
        raise ValueError(f"stale or inconsistent source attribution for {net}")
    return dict(instance=instance, register=signal, bit=bit, file=unit["source"],
                line=span["line"], column=span["column"], sv_line=rtl["line"],
                next_line=reg["drivers"]["next"]["source"]["line"], pin=port,
                bel=design["cells"][cell]["attributes"]["NEXTPNR_BEL"])


def clock(timing):
    c, = timing["clocks"]
    binding, = timing["clock_bindings"]
    if (c["port"] != "clk" or c["rise_ns"] != "0" or not c["default_waveform"]
            or binding["root_port"] != "clk" or binding["instance"] != "UartTx.queue"
            or timing["sta"] != "not_run" or len(c["sources"]) != 1):
        raise ValueError("expected one direct rising clock at both instances")
    hz = int(c["frequency_hz"])
    if hz * int(c["period_ns"]) != 10**9:
        raise ValueError("clock frequency and period disagree")
    return hz


def check_routed(report, cells, path):
    freq = report["fmax"]
    sync = f"posedge {NET}"
    if set(freq) != {NET} or abs(freq[NET]["achieved"] - 1e6/path["delay_ps"]) > 0.001:
        raise ValueError("routed clock or path delay differs from SDF")
    paths = [p for p in report["critical_paths"] if p["from"] == p["to"] == sync]
    chain, = paths
    kinds = {"clk-to-q": "CLK_Q", "routing": "INTERCONNECT", "logic": "IOPATH", "setup": "SETUP"}
    for step, (pin, kind, ps, _) in zip(chain["path"], path["path"], strict=True):
        dst = step["to"]
        if (pin != dst["cell"] + "/" + dst["port"] or kind != kinds[step["type"]]
                or abs(step["delay"]*1000-ps) > 0.001):
            raise ValueError(f"SDF path step differs from routed report: {pin}")
    expected = {(key, port) for key, cell in cells.items()
                if cell["parameters"].get("DFF_ENABLE") == "1"
                for port, bits in cell["connections"].items()
                if bits and port in ("I0", "I1", "I2", "I3", "CEN", "SR")}
    observed = {(end["cell"], end["port"]) for net in report["detailed_net_timings"]
                for end in net["endpoints"]}
    if observed != expected | {("tx$sb_io", "D_OUT_0"), ("ready_in$sb_io", "D_OUT_0")}:
        raise ValueError("incomplete or unexpected routed endpoint set")


def audit(run, scene, context, routed):
    design, report = run["design"], run["report"]
    cells, settings = design["cells"], design["settings"]
    hz = clock(scene["timing"])
    if (float(settings["target_freq"]) != hz or settings["arch.type"] != "hx1k"
            or settings["arch.package"] != "tq144" or settings["placer"] != "heap"
            or settings["router"] != "router1" or int(settings["place"], 2) != 1
            or int(settings.get("route", "0"), 2) != int(routed)):
        raise ValueError("wrong device, stage, options or applied frequency")
    actual = Counter(v["type"] for v in cells.values())
    usage = report["utilization"]
    if (any(c["used"] != actual[k] or c["used"] > c["available"] for k, c in usage.items())
            or set(actual) - usage.keys()):
        raise ValueError("wrong physical resource count")
    placed = {n.removesuffix("$sb_io"): c["attributes"]["NEXTPNR_BEL"]
              for n, c in cells.items() if c["type"] == "SB_IO"}
    if placed != context["bels"] or set(placed) != pinout(context["pcf"]).keys():
        raise ValueError("physical pins do not match PCF")
    wires = design["netnames"]
    clock_bits = wires[NET]["bits"]
    for key, cell in cells.items():
        if cell["parameters"].get("DFF_ENABLE") == "1":
            if (cell["connections"]["CLK"] != clock_bits or cell["parameters"]["NEG_CLK"] != "0"
                    or cell["parameters"]["ASYNC_SR"] != "0"):
                raise ValueError(f"unexpected clock edge or asynchronous reset on {key}")
    routes = sum(n["attributes"].get("ROUTING", "").count("->") for n in wires.values())
    if bool(routes) != routed:
        raise ValueError("missing or unexpected physical routing")
    preferred = None
    if routed:
        if report["fmax"].get(NET, {}).get("constraint") != hz/1e6:
            raise ValueError("wrong applied clock constraint")
        sync = "posedge " + NET
        critical, = [p for p in report["critical_paths"] if p["from"] == p["to"] == sync]
        sink = critical["path"][-1]["to"]
        preferred = sink["cell"] + "/" + sink["port"]
    path = maximum(run["sdf"], cells, preferred)
    if routed:
        check_routed(report, cells, path)
    start, end = [origin(path["path"][i][0], design, scene["map"], context["sv"], context["sources"])
                  for i in (0, -1)]
    slack = 10**12//hz - path["delay_ps"]
    rate, status, target = run["clock_log"][-1]
    if (target != hz/1e6 or (status == "PASS") != (slack >= 0)
            or run["exit"] != int(routed and slack < 0)
            or routed and abs(rate - 1e6/path["delay_ps"]) > 0.0051):
        raise ValueError("timing verdict or tool exit does not match the measured path")
    return dict(resources=usage, routing_switches=routes, log_mhz=rate, start=start, end=end,
                slack_ps=slack, status=status, exit=run["exit"], **path)
