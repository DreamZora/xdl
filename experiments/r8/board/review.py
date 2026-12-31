"""Check critical paths, clock fanout, target and source identity from reduced evidence."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from .route import file_hash, inputs

# Historical maps have a distinct generated namespace, including comments.
RTL_PREFIX = {"xdl-rtl-map-v1": "xdl", "xumi-rtl-map-v1": "xumi"}

PORTS = dict(sys_clk="G2", rst_n="D6", gpio="B11", uart_tx="L4", done="B2",
             fault="C2", wd_reset="C1")
UART = dict(clk="G2", tx="L4", ready_in="B2", rst="B11", valid_in="C11",
            **dict(zip([f"data_in[{i}]" for i in range(8)], "A10 A11 A9 B10 B9 C10 A7 A8".split())))
RATE = {"mcu": {"sys_clk": 25000000, "io_clk": 12500000}, "uart": {"clk": 25000000}}


def counts(design):
    return dict(Counter(v["type"] for v in design["cells"].values()))


def collect(data, work, mapping):
    mcu = data["case"] == "mcu"
    sv = "design.sv" if mcu else "uart.sv"
    mapped = json.loads((work/"mapped.json").read_bytes())["modules"]["board" if mcu else "UartTx"]
    design = json.loads((work/"physical.json").read_bytes())["modules"]["top"]
    report = json.loads((work/"report.json").read_bytes())
    nets = design["netnames"]
    clocks = {nets[n]["bits"][0]: n for n in report["fmax"]}
    regs = Counter()
    io, generators, endpoints = {}, {}, {}
    for key, cell in design["cells"].items():
        kind, conn, attrs = cell["type"], cell["connections"], cell["attributes"]
        if kind == "TRELLIS_FF":
            if cell["parameters"]["CLKMUX"] != "CLK":
                raise ValueError("unexpected clock mux")
            regs[clocks[conn["CLK"][0]]] += 1
        elif kind == "TRELLIS_IO":
            port, = [n if len(v["bits"]) == 1 else f"{n}[{v['bits'].index(conn['B'][0])}]"
                     for n, v in design["ports"].items() if conn["B"][0] in v["bits"]]
            io[port] = dict(direction=cell["parameters"]["DIR"], site=attrs["LOC"], bel=attrs["NEXTPNR_BEL"],
                            pull=attrs["PULLMODE"], standard=attrs["IO_TYPE"], wires=conn)
        elif kind in ("DCCA", "CLKDIVF"):
            generators[key] = dict(kind=kind, wires=conn, params=cell["parameters"], bel=attrs["NEXTPNR_BEL"])
    for path in report["critical_paths"]:
        if path["from"] != path["to"] or path["from"] == "<async>":
            continue
        for step in (path["path"][0], path["path"][-1]):
            name = step["to"]["cell"]
            placed, logic = design["cells"][name], mapped["cells"][name]
            if (placed["type"] != "TRELLIS_FF" or logic["type"] != "TRELLIS_FF"
                    or placed["attributes"]["src"] != logic["attributes"]["src"]):
                raise ValueError("unmapped register endpoint")
            q, = logic["connections"]["Q"]
            aliases = {n: dict(bit=v["bits"].index(q), src=v["attributes"]["src"])
                       for n, v in mapped["netnames"].items() if q in v["bits"]
                       and sv+":" in v["attributes"].get("src", "")}
            endpoints[name] = dict(source=logic["attributes"]["src"].split("|")[0],
                                   clock=clocks[placed["connections"]["CLK"][0]],
                                   aliases=aliases, bel=placed["attributes"]["NEXTPNR_BEL"])
    hashes = {n: file_hash(work/n) for n in
              ("mapped.json", "physical.json", "report.json", "device.cfg")}
    routes = sum(v["attributes"].get("ROUTING", "").count("->") for v in nets.values())
    log = (work/"run.log").read_text()
    entries = re.findall(r"Max frequency for clock +'([^']+)': ([.\d]+) MHz "
                         r"\((PASS|FAIL) at ([.\d]+) MHz\)", log)
    data["frequency_log"] = [[n, float(f), state, float(t)] for n, f, state, t in entries]
    data.update(report=report, hashes=hashes, registers=dict(regs), clocks={v: k for k, v in clocks.items()},
                mapped=counts(mapped), physical=counts(design), routing_switches=routes,
                io=io, generators=generators, endpoints=endpoints, settings=design["settings"],
                sv=(work/sv).read_text(), mapping=mapping, config=(work/"device.cfg").read_text()[:64])
    return json.loads(re.sub(r'/(?:[^/"\\]+/)*share/yosys/', '$YOSYS/', json.dumps(data)))


def origin(name, data, work):
    mapping = data["mapping"]
    top = mapping["top"]
    endpoint = data["endpoints"][name]
    rtl = data["sv"].splitlines()
    matches = []
    for net, alias in (endpoint.get("prior", {}) | endpoint["aliases"]).items():
        local = net.removeprefix("mcu.") if top == "R8Top" else net
        parent, _, sig = (top+"."+local).rpartition(".")
        if parent not in mapping["paths"]:
            continue
        unit = mapping["definitions"][mapping["paths"][parent]]
        reg = unit["signals"].get(sig, {})
        if reg.get("role") != "reg":
            continue
        at, sv, bit = reg["source"], reg["sv"], alias["bit"]
        source = (work/unit["source"]).read_text().splitlines()[at["line"]-1]
        line = rtl[sv["line"]-1]
        marker = f":{sv['line']}.{sv['column']}-{sv['line']}.{sv['end_column']}"
        if (marker not in alias["src"] or line[sv["column"]-1:sv["end_column"]-1] != sig
                or source[at["column"]-1:at["end_column"]-1] != sig
                or not reg["lsb"] <= bit <= reg["msb"]):
            raise ValueError("inconsistent register source")
        matches.append(dict(instance=parent, signal=sig, bit=bit, file=unit["source"],
                            line=at["line"], sv_line=sv["line"]))
    if matches:
        return dict(bel=endpoint["bel"], registers=sorted(matches, key=lambda r: (r["instance"], r["signal"])))
    # Yosys can drop all names attached to Q. Retain the generating process.
    match = re.fullmatch(r"(?:design|uart)\.sv:(\d+)\.\d+-\d+\.\d+", endpoint["source"])
    if not match:
        raise ValueError("missing register source")
    n = int(match[1])
    unit_name = max((u["sv"]["line"], k) for k, u in mapping["definitions"].items() if u["sv"]["line"] < n)[1]
    unit = mapping["definitions"][unit_name]
    prefix = RTL_PREFIX[mapping["format"]]
    where = re.search(r"always @.+// " + re.escape(prefix) + r":(\d+):(\d+)", rtl[n-1])
    if not where:
        raise ValueError("missing process attribution")
    line, column = int(where[1]), int(where[2])
    if not any((d["at"]["line"], d["at"]["column"]) == (line, column)
               for d in unit["domains"].values()):
        raise ValueError("wrong domain declaration")
    if "rising(" not in (work/unit["source"]).read_text().splitlines()[line-1]:
        raise ValueError("wrong clock in source")
    paths = [key for key, value in mapping["paths"].items() if value == unit_name]
    return dict(bel=endpoint["bel"], process=dict(file=unit["source"], line=int(where[1]),
                sv_line=n, possible_instances=paths))


def clocks(data):
    is_mcu = data["case"] == "mcu"
    physical = data["io"]
    ports = PORTS if is_mcu else UART
    if ({k: v["site"] for k, v in physical.items()} != ports
            or any(v["standard"] != "LVCMOS33" for v in physical.values())):
        raise ValueError("incomplete or wrong pin assignment")
    buffers = data["generators"]
    edges = {g["wires"]["CLKO"][0]: g["wires"]["CLKI"][0]
             for g in buffers.values() if g["kind"] == "DCCA"}
    root = "sys_clk" if is_mcu else "clk"
    source = physical[root]["wires"]["O"][0]
    expected = {source: root}
    if is_mcu:
        pad, div = physical["gpio"], buffers["half"]
        if (pad["direction"] != "BIDIR" or pad["pull"] != "DOWN" or not all(pad["wires"][p] for p in "IOT")
                or div["kind"] != "CLKDIVF" or div["params"]["DIV"] != "2.0"):
            raise ValueError("wrong primitive or unused GPIO wire")
        feed, = div["wires"]["CLKI"]
        if edges.get(feed, feed) != source:
            raise ValueError("wrong clock parent")
        expected[div["wires"]["CDIVX"][0]] = "io_clk"
    names = {net: expected[edges.get(bit, bit)] for net, bit in data["clocks"].items()}
    t = data["mapping"]["timing"]
    rates = {c["port"]: int(c["frequency_hz"]) for c in t["clocks"]}
    if (rates != RATE[data["case"]] or t["unconstrained_clocks"] or t["exceptions"]
            or set(names.values()) != rates.keys() or len(names) != len(rates)
            or set(data["registers"]) != set(names) or sum(data["registers"].values()) != data["physical"]["TRELLIS_FF"]
            or names.keys() != data["report"]["fmax"].keys()):
        raise ValueError("wrong clocks or incomplete register coverage")
    return names


def timing(data, names, work):
    results, other = {}, []
    for p in data["report"]["critical_paths"]:
        src, dst, chain = p["from"], p["to"], p["path"]
        delay = sum(round(a["delay"]*1000) for a in chain)
        if src != dst or src == "<async>":
            other.append(dict(start=src, end=dst, delay_ps=delay))
            continue
        net = src.removeprefix("posedge ")
        pin = names[net]
        rate = RATE[data["case"]][pin]
        r = data["report"]["fmax"][net]
        start, end = (chain[i]["to"]["cell"] for i in (0, -1))
        if (src != "posedge "+net or r["constraint"] != rate/1e6 or abs(1e6/r["achieved"]-delay) > 0.1
                or pin in results or any(data["endpoints"][n]["clock"] != net for n in (start, end))):
            raise ValueError("constraint or critical path mismatch")
        wire = sum(round(a["delay"]*1000) for a in chain if a["type"] == "routing")
        placed, routed = [item for item in data["frequency_log"] if item[0] == net]
        if (abs(routed[1]-r["achieved"]) > .0051
                or any(t != rate/1e6 or (status == "PASS") != (f >= t)
                       for _, f, status, t in (placed, routed))):
            raise ValueError("wrong placement or route frequency log")
        results[pin] = dict(placed_mhz=placed[1], placed_status=placed[2], route_status=routed[2],
                            clock_hz=rate, registers=data["registers"][net], delay_ps=delay, wire_ps=wire,
                            slack_ps=10**12//rate-delay, fmax_mhz=round(r["achieved"], 3),
                            start=origin(start, data, work), end=origin(end, data, work))
    if len(results) != len(names) or data["route"]["exit"] != int(any(r["slack_ps"] < 0 for r in results.values())):
        raise ValueError("incomplete timing report or verdict")
    return results, other


def compare_uart(data):
    from ...stage11.__main__ import HERE, verify
    import gzip

    result = verify(HERE)
    old = json.loads(gzip.decompress((HERE/"evidence.json.gz").read_bytes()))
    if (old["sv"] != data["sv"] or old["scenes"]["40"]["timing"] != data["mapping"]["timing"]
            or old["manifest"]["target"]["selected"]["device"] == data["target"]["selected"]["device"]):
        raise ValueError("UART design or target baseline mismatch")
    prior = result["periods_ns"]["40"]["L3"]
    return dict(device=result["target"]["device"], evidence_sha256=result["evidence_sha256"],
                delay_ps=prior["delay_ps"], slack_ps=prior["slack_ps"], registers=prior["registers"],
                start=prior["start"], end=prior["end"])


def reset_guard(data):
    """Two writable memories require immediate inhibition on reset assertion."""
    units = data["mapping"]["definitions"]
    prefix = RTL_PREFIX[data["mapping"]["format"]]
    for name, memory in (("SharedRam", "cells"), ("R8Top", "bytes$slots")):
        write = units[name]["memories"][memory]["write"]
        expected = None if data.get("before_reset_fix") else dict(active_high=False, signal="rst_n")
        if (write.get("async_assertion") != expected
                or data["sv"].count(f"if (rst_n && {prefix}$"+memory+"$ram$write") != int(expected is not None)):
            raise ValueError("wrong asynchronous RAM write inhibition")


def summarize(data, case, seed=41):
    with TemporaryDirectory() as tmp:
        work, _, named = inputs(Path(tmp), case)
        if any(data[k] != v for k, v in named.items()):
            raise ValueError("stale inputs, board or target selection")
        settings, mapping = data["settings"], data["mapping"]
        cmd = data["tools"]["pnr"]
        if (settings["arch.type"] != "lfe5u_85f" or settings["arch.speed"] != "6"
                or settings["arch.package"] != "CABGA381" or settings["placer"] != "heap"
                or settings["router"] != "router1" or int(settings["route"], 2) != 1
                or cmd[cmd.index("--seed")+1] != str(seed) or "LFE5U-85F-6CABGA381" not in data["config"]
                or not data["routing_switches"] or data["synth"]["exit"]):
            raise ValueError("wrong device, speed, seed or incomplete route")
        coverage = data["report"]["utilization"]
        if (any(v["used"] != data["physical"].get(k, 0) or v["used"] > v["available"]
                for k, v in coverage.items()) or set(data["physical"]) - coverage.keys()
                or data["physical"]["TRELLIS_FF"] != data["mapped"]["TRELLIS_FF"]):
            raise ValueError("resource count mismatch")
        mcu = case == "mcu"
        td = "board.xdlt" if mcu else "uart.xdlt"
        if (mapping["outputs"]["sv"]["sha256"] != sha256(data["sv"].encode()).hexdigest()
                or mapping["timing_files"] != [dict(file=td, sha256=file_hash(work/td))]
                or any(file_hash(work/k) != v for k, v in mapping["sources"].items())):
            raise ValueError("source, timing or SV mismatch")
        if mcu:
            project = data["project"]
            reset_guard(data)
            if (data["trace"]["debug.json"] != data["hashes"]["mapped.json"]
                    or any(not item["raw"] for item in data["endpoints"].values())):
                raise ValueError("diagnostic mapping does not match routed design")
            if (mapping["sources"] != project["sources"] or project["cache"] != "handoff" or project["debug"]
                    or project["clocks_hz"] != RATE[case] or project["uart_div"] != 25
                    or mapping["images"] != {k: v["sha256"] for k, v in project["images"].items()}
                    or data["simulation"]["bidir"] != "BIDIR 7"
                    or data["simulation"]["mapped"] != data["simulation"]["firmware"]
                    or not re.fullmatch(r"R8 52380a \d+ 1 [1-9]\d*", data["simulation"]["firmware"])):
                raise ValueError("wrong MCU configuration, image or pin trace")
        timed, other = timing(data, clocks(data), work)
    return dict(case=case, target=data["target"]["selected"], tools=data["tools"],
                before_reset_fix=data.get("before_reset_fix", False),
                definitions=len(mapping["definitions"]), instances=len(mapping["paths"]),
                io={k: v["site"] for k, v in data["io"].items()},
                hashes=data["hashes"], sv_sha256=mapping["outputs"]["sv"]["sha256"],
                images=mapping.get("images", {}), warnings=data["synth"]["warnings"]+data["route"]["warnings"],
                simulation=data.get("simulation"), unmargined_paths=other, clocks=timed,
                unconstrained_io=mapping["timing"]["unconstrained_io"],
                mapped=data["mapped"], resources={k: v for k, v in coverage.items()
                                                if v["used"] or k in ("DP16KD", "MULT18X18D")},
                routing_switches=data["routing_switches"], uart_baseline=None if mcu else compare_uart(data))
