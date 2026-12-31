"""Independent fixture checks for the HX1K layout and reported same-clock maxima."""
from collections import Counter
import re

from xumi_tools.coverage import number, require
from xumi_tools.coverage.paths import one, subset
from . import PCF, PERIODS

RESOURCES = dict(ICESTORM_LC=103, SB_GB=3, SB_IO=65, ICESTORM_RAM=1)
CLOCK_NET = {name: name + "$SB_IO_IN_$glb_clk" for name in PERIODS}


def fixture(chipdb):
    table = chipdb.read_text().split(".pins tq144\n", 1)[1].split("\n\n", 1)[0]
    sites = {pin: f"X{x}/Y{y}/io{i}" for pin, x, y, i in map(str.split, table.splitlines())}
    pins = re.findall(r"^set_io (\S+) (\d+)$", PCF.read_text(), re.M)
    require(len(set(dict(pins).values())) == len(pins) == 65, "invalid test package")
    return {port: sites[pin] for port, pin in pins}


def mismatches(top, sites):
    actual = {}
    for name, port in top["ports"].items():
        for i, bit in enumerate(port["bits"]):
            label = name if len(port["bits"]) == 1 else f"{name}[{i}]"
            io = top["cells"][label + "$sb_io"]
            require(io["type"] == "SB_IO" and one(io["connections"]["PACKAGE_PIN"]) == bit,
                    f"broken pin connection: {label}")
            actual[label] = io["attributes"]["NEXTPNR_BEL"]
    require(sites.keys() == actual.keys(), "different port set")
    return sorted(k for k in sites if sites[k] != actual[k])


def hardware(top, report):
    settings, cells = top["settings"], top["cells"]
    require(subset(settings, {"arch.type": "hx1k", "arch.package": "tq144",
                              "placer": "heap", "router": "router1"})
            and all(int(settings[k], 2) == 1 for k in ("pack", "place", "route")),
            "wrong target or unfinished route")
    require(Counter(c["type"] for c in cells.values()) == RESOURCES
            and {k: v["used"] for k, v in report["utilization"].items() if v["used"]} == RESOURCES,
            "different physical resources")

    clocks = {}
    for name, net in CLOCK_NET.items():
        gb = cells["$gbuf_" + net]
        pad = one(cells[name + "$sb_io"]["connections"]["D_IN_0"])
        clk = one(top["netnames"][net]["bits"])
        require(gb["type"] == "SB_GB" and one(gb["connections"]["USER_SIGNAL_TO_GLOBAL_BUFFER"]) == pad
                and one(gb["connections"]["GLOBAL_BUFFER_OUTPUT"]) == clk, f"wrong clock tree: {name}")
        clocks[name] = clk
    regs = [c for c in cells.values() if c["type"] == "ICESTORM_LC" and c["parameters"]["DFF_ENABLE"] == "1"]
    require(len(set(clocks.values())) == 2 and all(c["parameters"]["NEG_CLK"] == "0" for c in regs)
            and Counter(one(c["connections"]["CLK"]) for c in regs)
            == {clocks["tx_clk"]: 8, clocks["rx_clk"]: 57}, "wrong register clocks")

    ram = cells["history.0.0_RAM"]
    pins = ram["connections"]
    mode = dict(READ_MODE="00", WRITE_MODE="00", NEG_CLK_R="0", NEG_CLK_W="0")
    mode.update({f"INIT_{i:X}": "x" * 256 for i in range(16)})
    site = ram["attributes"]["NEXTPNR_BEL"]
    require(ram["type"] == "ICESTORM_RAM" and ram["parameters"] == mode and site.endswith("/ram")
            and one(pins["RCLK"]) == one(pins["WCLK"]) == clocks["rx_clk"],
            "wrong RAM mode or clock")
    require(all(one(pins[f"RADDR_{i}"]) == one(cells[f"address[{i}]$sb_io"]["connections"]["D_IN_0"])
                for i in range(8)) and one(pins["RCLKE"]) == one(cells["read_en$sb_io"]["connections"]["D_IN_0"])
            and len({one(pins[f"RDATA_{i}"]) for i in range(16)}) == 16, "wrong RAM interface")
    return site


def critical(top, report, name):
    net = CLOCK_NET[name]
    event = "posedge " + net
    matching = [p["path"] for p in report["critical_paths"] if p["from"] == p["to"] == event]
    require(len(matching) == 1 and matching[0], f"missing or duplicate path: {name}")
    path, cells = matching[0], top["cells"]
    require(path[0]["type"] == "clk-to-q" and path[-1]["type"] == "setup"
            and all(a["to"] == b["from"] for a, b in zip(path, path[1:])), "broken critical path")
    start, end = path[0]["from"]["cell"], path[-1]["to"]["cell"]
    clk = one(top["netnames"][net]["bits"])
    require(all(one(cells[k]["connections"]["CLK"]) == clk for k in (start, end)), "wrong endpoint clock")
    delay = 0
    for segment in path:
        a, b = segment["from"], segment["to"]
        wires = [one(cells[p["cell"]]["connections"][p["port"]]) for p in (a, b)]
        if segment["type"] == "routing":
            require(wires[0] == wires[1] == one(top["netnames"][segment["net"]]["bits"]), "wrong path net")
        else:
            require(segment["type"] in ("clk-to-q", "setup", "logic") and a["cell"] == b["cell"],
                    "invalid cell arc")
        require(number(segment["delay"]) >= 0, "negative arc delay")
        delay += round(segment["delay"] * 1000)
    freq = report["fmax"][net]
    mhz = number(freq["achieved"])
    require(delay > 0 and mhz > 0 and round(1e6 / mhz) == delay, "inconsistent maximum frequency")
    target = number(freq["constraint"])
    require(target > 0, "invalid constraint")
    return dict(target_mhz=target, achieved_mhz=round(mhz, 6), start=start, end=end,
                delay_ps=delay, slack_ps=round(1e6 / target) - delay)


def measure(top, report, log, periods=PERIODS):
    require(set(report["fmax"]) == set(CLOCK_NET.values()), "wrong clock set")
    paths = {name: critical(top, report, name) for name in CLOCK_NET}
    for name, path in paths.items():
        target = path["target_mhz"]
        require(target * periods[name] == 1000, f"wrong primary period: {name}")
        require(log.count(f"constraining clock net '{name}' to {target:.2f} MHz") == 1,
                f"missing actual primary constraint: {name}")
    return paths
