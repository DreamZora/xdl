"""Check both physical placements against the same independent arithmetic history."""
from collections import Counter
import json
from pathlib import Path
import re

from ..stage53db.__main__ import MODEL, dsp_cell
from ..stage53dsp.sim import digest, require
from ..syntax.verify_rtl import run

BENCH = Path(__file__).with_name("bench.v")
CONTROLS = dict(CE=["1"], AHOLD=["0"], BHOLD=["0"], IRSTTOP=["0"], IRSTBOT=["0"],
                ORSTTOP=["0"], ORSTBOT=["0"])


def stimulus():
    # Fill all unreset pipeline stages before the first visible result.
    for i in range(5):
        yield False, True, 231, 169
    for i in range(21):
        yield i == 5, i in (7, 14, 15), 255 - 3*i, 31 + i
    for a in range(256):
        for b in range(256):
            yield False, False, a, b
    for i in range(5):
        yield False, False, 0, 0


def vectors(signed, stages):
    def integer(x):
        return x - 256 if signed and x >= 128 else x

    history = []
    result = 0
    for i, (pulse, rst, a, b) in enumerate(stimulus()):
        # Only x, y and p are cleared. A reset suppresses this capture and
        # inserts a zero into the future stream, without flushing older work.
        prior = result
        result = 0 if rst else history[i - stages - 1]
        history.append(0 if rst else (integer(a) * integer(b)) & 65535)
        yield f"{2*pulse+rst:x}{a:02x}{b:02x}{prior:04x}{result:04x}\n"


def unpack(top, mapped, signed, registered):
    """Adapt packed pins only after checking the constants removed by nextpnr."""
    cells = top["cells"]
    hard, = (v for v in cells.values() if v["type"] == "ICESTORM_DSP")
    original = dsp_cell(mapped)
    p = original["parameters"]
    require(p == hard["parameters"] and all(int(p[f"{port}_SIGNED"], 2) == signed for port in "AB"),
            "DSP mode or sign drift")
    extend = signed and not int(p["MODE_8x8"], 2)
    bus = original["connections"]
    pins = hard["connections"]
    directions = hard["port_directions"]
    require(pins.keys() == directions.keys(), "incomplete DSP pin directions")
    active, packed = set(), {}
    for port in ("A", "B", "O"):
        count = 32 if port == "O" else 16
        require(len(bus[port]) == count, f"mapped width {port}")
        bits = []
        for i in range(count):
            name = f"{port}_{i}"
            require(directions[name] == ("output" if port == "O" else "input"), name)
            wire = pins[name]
            if port != "O" and i >= 8:
                if not extend:
                    require(not wire and bus[port][i] == "0", f"invalid zero extension {name}")
                    bits.append("0")
                    continue
                require(wire == bits[7:8] and bus[port][i] == bus[port][7], f"sign extension {name}")
            require(len(wire) == 1 and type(wire[0]) is int, f"missing {name}")
            active.add(name)
            bits.extend(wire)
        packed[port] = bits
    if registered:
        pad, = (c["connections"]["D_IN_0"] for c in cells.values()
                if c["type"] == "SB_IO" and c["connections"]["PACKAGE_PIN"] == top["ports"]["clk"]["bits"])
        clock, = (c["connections"]["GLOBAL_BUFFER_OUTPUT"] for c in cells.values()
                  if c["type"] == "SB_GB" and c["connections"]["USER_SIGNAL_TO_GLOBAL_BUFFER"] == pad)
        require(len(clock) == 1 and pins["CLK"] == clock and bus["CLK"] == mapped["ports"]["clk"]["bits"],
                "disconnected clock")
        packed["CLK"] = clock
        active.add("CLK")
        # nextpnr 0.9 ice40/pack.cc:set_net_constant disconnects CE=1 and
        # non-clock controls tied to 0. An arbitrary open input is not zero.
        for pin, constant in CONTROLS.items():
            require(not pins[pin] and bus[pin] == constant and directions[pin] == "input", pin)
            packed[pin] = constant
    require(active == {k for k, w in pins.items() if w} and packed.keys() == bus.keys(),
            "unexpected DSP pins")
    hard.update(type="SB_MAC16", connections=packed, port_directions=original["port_directions"])


def simulate(work, model, top, routed, edges):
    label = "physical" if routed else "mapped"
    rtl, executable = label + ".v", label + ".vvp"
    load = "read_json adapted.json" if routed else "read_json net.json; check -assert Product"
    run(work, "yosys", "-qp", f"{load}; write_verilog -noattr {rtl}")
    extra = ["-DROUTED"] if routed else []
    run(work, "iverilog", "-g2005", "-DNO_ICE40_DEFAULT_ASSIGNMENTS", "-s", "bench", f"-Pbench.ROWS={edges}", *extra,
        "-o", executable, model, rtl, BENCH)
    modules = re.findall(r'\.scope module, "[^"]+" "([^"]+)"', (work/executable).read_text())
    kinds = Counter(c["type"] for c in top["cells"].values())
    require(Counter(modules) == kinds + Counter(["bench", "top" if routed else "Product"]),
            "unexpected elaborated primitives")
    out = run(work, "vvp", executable, timeout=120)
    require(out == f"PASS {edges} {3*edges+1}\n", f"{work}/{label}: {out[:200]}")
    return dict(cells=kinds, rtl=digest(work/rtl), observations=3*edges+1)


def replay(work: Path, model: Path, signed: bool, stages: int) -> dict:
    model = model.resolve(strict=True)
    require(digest(model) == MODEL and stages in (2, 3), "unexpected model or latency")
    rows = list(vectors(signed, stages))
    require(len(rows) == 65567, "incomplete stimulus")
    require(all(int(rows[i][-5:-1], 16) != 0 for i in (13, 21)), "in-flight reset check not exercised")
    (work/"vectors.hex").write_text("".join(rows))
    result = dict(vectors=digest(work/"vectors.hex"), bench=digest(BENCH), pairs=65536, edges=len(rows))
    for name in ("internal", "external"):
        path = work/name
        mapped = json.loads((path/"net.json").read_bytes())["modules"]["Product"]
        route = json.loads((path/"routed.json").read_bytes())
        top = route["modules"]["top"]
        unpack(top, mapped, signed, name == "internal")
        (path/"adapted.json").write_text(json.dumps(route, sort_keys=True))
        result[name] = dict(mapped=simulate(path, model, mapped, False, len(rows)),
                            routed=simulate(path, model, top, True, len(rows)))
    return result
