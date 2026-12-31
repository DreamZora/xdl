"""Independently sum each post-route synchronous path through the replacement."""
import json
from math import ceil

from xumi_tools.coverage import require
from ..stage53db.audit import CLOCK, EVENT, parse_sdf
from ..stage53db.library import packed


def trace(top, config, stages):
    """Follow pad bit -> input DFF -> bypass -> delay DFFs -> output DFF -> pad."""
    settings = top["settings"]
    require(settings["arch.type"] == "up5k" and settings["arch.package"] == "sg48"
            and int(settings["route"], 2) and float(settings["target_freq"]) == 50e6, "wrong target")
    cells = top["cells"]
    (mac, hard), = [(n, c) for n, c in cells.items() if c["type"] == "ICESTORM_DSP"]
    require({k: int(v, 2) for k, v in hard["parameters"].items()} == config
            and not config["A_REG"], "wrong bypass configuration")
    pins = {k: b for k, b in hard["connections"].items() if b}

    def attached(kind, pin, wire):
        matches = [n for n, c in cells.items() if c["type"] == kind and c["connections"][pin] == wire]
        require(len(wire) == len(matches) == 1, f"missing or ambiguous {kind}/{pin}")
        return matches[0]

    def pad(name, i, direction="D_IN_0"):
        key = attached("SB_IO", "PACKAGE_PIN", [top["ports"][name]["bits"][i]])
        return cells[key]["connections"][direction]

    def global_net(port):
        key = attached("SB_GB", "USER_SIGNAL_TO_GLOBAL_BUFFER", pad(port, 0))
        return cells[key]["connections"]["GLOBAL_BUFFER_OUTPUT"]

    clk, rst = global_net("clk"), global_net("rst")
    visited = set()

    def register(wire, reset):
        n = attached("ICESTORM_LC", "I0", wire)
        cell = cells[n]
        expected = dict(NEG_CLK=0, SET_NORESET=0, ASYNC_SR=0, DFF_ENABLE=1, LUT_INIT=2,
                        CIN_SET=0, CIN_CONST=0, CARRY_ENABLE=0)
        require({k: int(v, 2) for k, v in cell["parameters"].items()} == expected,
                "register function changed")
        conn = {k: v for k, v in cell["connections"].items() if v}
        q = conn["O"]
        expect = dict(CLK=clk, I0=wire, O=q)
        if reset:
            expect["SR"] = rst
        require(conn == expect and n not in visited, "register reset, clock or alias")
        visited.add(n)
        return n, q

    sources = {}
    for operand in "AB":
        for i in range(8):
            n, wire = register(pad(operand.lower(), i), True)
            key = f"{operand}_{i}"
            require(pins[key] == wire, "wrong operand order")
            sources[key] = n
        if config["A_SIGNED"] and not config["MODE_8x8"]:
            for i in range(8, 16):
                key = f"{operand}_{i}"
                require(pins[key] == wire, "wrong sign extension")
                sources[key] = n
    require(pins.keys() == sources.keys() | {f"O_{i}" for i in range(32)}, "extra or missing DSP pins")
    chains = []
    for i in range(16):
        wire = pins[f"O_{i}"]
        chain = []
        for index in range(stages + 1):
            n, wire = register(wire, index == stages)
            chain.append(n)
        require(wire == pad("result", i, "D_OUT_0"), "wrong output order")
        chains.append(chain)
    registers = {n for n, c in cells.items()
                 if c["type"] == "ICESTORM_LC" and int(c["parameters"]["DFF_ENABLE"], 2)}
    require(registers == visited, "unaccounted register")
    return mac, sources, chains


def check(work, config, data, stages):
    top = json.loads((work / "routed.json").read_bytes())["modules"]["top"]
    mac, sources, chains = trace(top, config, stages)
    nets, arcs, checks = parse_sdf(work / "timing.sdf")
    expect = {(packed(a), packed(b)): int(v) for (a, b), v in data.items() if packed(a) in sources}
    actual = {(a, b): v for (n, a, b), v in arcs.items() if n == mac}
    require(actual == expect, "missing or wrong DSP combinational delay")
    clocks = {dst[:-4]: delay for (_, dst), delay in nets.items() if dst.endswith("/CLK")}
    arrivals, paths = {}, []

    def launch(n):
        return clocks[n] + arcs[n, "CLK", "O"]

    def capture(n, arrival, rounded, start, region):
        setup = checks[n, "posedge", "I0"][0]
        require(checks[n, "negedge", "I0"][0] == setup, "unexpected edge dependence")
        total = arrival + setup - clocks[n]
        paths.append(dict(start=start, end=n, region=region, delay_ps=total,
                          ceil_ps=total + rounded - arrival))
        arrivals[n] = max(arrival, arrivals.get(n, 0))

    for (a, b), delay in data.items():
        pin = packed(a)
        i = int(b[2:-1])
        if pin not in sources or i >= 16:
            continue
        src, dst = sources[pin], chains[i][0]
        fixed = (launch(src) + nets[src + "/O", mac + "/" + pin]
                 + nets[mac + "/" + packed(b), dst + "/I0"])
        capture(dst, fixed + int(delay), fixed + ceil(delay), pin, "product")
    for chain in chains:
        for src, dst in zip(chain, chain[1:]):
            value = launch(src) + nets[src + "/O", dst + "/I0"]
            capture(dst, value, value, src, "fabric")

    report = json.loads((work / "report.json").read_bytes())
    endpoints = [(e["cell"], e["port"], round(e["delay"][1] * 1000))
                 for line in report["detailed_net_timings"] for e in line["endpoints"]
                 if line["event"] == e["event"] == EVENT]
    require(sorted(endpoints) == sorted((n, "I0", t) for n, t in arrivals.items()), "arrival mismatch")
    critical, = [p["path"] for p in report["critical_paths"] if p["from"] == p["to"] == EVENT]
    longest = max(p["delay_ps"] for p in paths)
    freq = report["fmax"][CLOCK]
    require(sum(round(p["delay"] * 1000) for p in critical) == longest
            and freq["constraint"] == 50 and abs(1e6 / freq["achieved"] - longest) < 1,
            "critical path mismatch")
    (work / "checks.json").write_text(json.dumps(paths, indent=2, sort_keys=True) + "\n")
    worst = max(paths, key=lambda p: p["ceil_ps"])
    return dict(product_paths=len(paths) - 16 * stages, fabric_paths=16 * stages,
                arrivals=len(arrivals), worst=worst,
                fabric_ps=max(p["ceil_ps"] for p in paths if p["region"] == "fabric"),
                period_ps=longest, ceil_ps=worst["ceil_ps"], slack_ps=20000 - worst["ceil_ps"],
                data_setup="met" if worst["ceil_ps"] <= 20000 else "violated")
