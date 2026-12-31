"""Target-specific adapter for an isolated, registered UP5K product.

The caller supplies the port contract and region. No Xumi source names are
used to infer the operation, clock, reset, sign or position in the data path.
"""
from copy import deepcopy
import re

from xumi_tools.coverage import require


def mode(cell):
    params = cell["parameters"]
    require(all(re.fullmatch("[01]+", x) for x in params.values()), "non-binary DSP mode")
    bits = {k: int(v, 2) for k, v in params.items()}
    signed, dual = bits["A_SIGNED"], bits["MODE_8x8"]
    fields = ("NEG_TRIGGER C_REG D_REG A_REG B_REG TOP_8x8_MULT_REG BOT_8x8_MULT_REG "
              "PIPELINE_16x16_MULT_REG1 PIPELINE_16x16_MULT_REG2 "
              "TOPADDSUB_LOWERINPUT TOPADDSUB_UPPERINPUT TOPADDSUB_CARRYSELECT "
              "BOTADDSUB_LOWERINPUT BOTADDSUB_UPPERINPUT BOTADDSUB_CARRYSELECT")
    select = 2 if dual else 3
    expected = dict.fromkeys(fields.split(), 0)
    expected.update(A_SIGNED=signed, B_SIGNED=signed, MODE_8x8=dual,
                    BOTOUTPUT_SELECT=select, TOPOUTPUT_SELECT=select)
    require(signed in (0, 1) and dual in (0, 1) and bits == expected,
            "only equal-sign, all-bypass multiplication is covered")
    return bool(signed), 8 if dual else 16


def pins(module, contract):
    """Input/output pin order is semantic. Reject port aliases and extra interfaces."""
    ports = module["ports"]
    names = [contract["clock"], contract["reset"], *contract["operands"], contract["result"]]
    require(len(set(names)) == len(names) == 5 and set(names) == set(ports), "port set")
    result = []
    for name, width in zip(names, [1, 1, 8, 8, 16], strict=True):
        port = ports[name]
        require(port["direction"] == ("output" if width == 16 else "input")
                and len(port["bits"]) == width and not port.get("upto")
                and not port.get("offset"), f"wrong port {name}")
        result.extend(port["bits"])
    require(len(set(result)) == 34 and all(type(x) is int for x in result), "pin aliases")
    return result


def location(cfg, index):
    if isinstance(cfg, list):
        return cfg[index]
    # Only the legacy iceproduct-v1 contract encoded a region as a grid.
    if index == 32:
        return cfg["dsp"]
    col = cfg["columns"][index % 2]
    row = cfg["rows"][index // 8]
    site = cfg["sites"][(index % 8) // 2]
    return f"X{col}/Y{row}/lc{site}"


def prepare(original, contract, policy):
    """Constrain only an exact external-register, low-16-bit product graph."""
    require(policy in ("auto", "cluster", "dual"), "unknown layout")
    net = deepcopy(original)
    m = net["modules"][contract["top"]]
    clk, rst, *bus = pins(m, contract)
    registers = {}
    mac = None
    for cell in m["cells"].values():
        require("BEL" not in cell.get("attributes", {}), "existing BEL constraint")
        if cell["type"] == "SB_MAC16" and mac is None:
            mac = cell
            continue
        require(cell["type"] == "SB_DFFSR", "expected synchronous register")
        wire = cell["connections"]
        require(set(wire) == {"D","Q","C","R"} and wire["C"] == [clk] and wire["R"] == [rst],
                "register clock or reset")
        d, = wire["D"]
        q, = wire["Q"]
        key = d if d in bus[:16] else q
        require((d in bus[:16]) != (q in bus[16:]) and key not in registers,
                "only one register at each input and output")
        registers[key] = cell
    require(mac is not None and set(registers) == set(bus), "incomplete product boundary")
    signed, width = mode(mac)
    require(width == 16, "expected original 16x16 synthesis output")
    wires = mac["connections"]
    require(set(wires) == {"A", "B", "O"} and len(wires["O"]) == 32, "unexpected MAC controls")
    q = [registers[b]["connections"]["Q"][0] for b in bus[:16]]
    d = [registers[b]["connections"]["D"][0] for b in bus[16:]]
    require(len(set(q + d)) == 32 and not (set(q+d) & {clk, rst, *bus})
            and all(type(x) is int for x in q+d) and wires["O"][:16] == d,
            "product bit order")
    for k, data in (("A", q[:8]), ("B", q[8:])):
        require(wires[k] == data + [data[-1] if signed else "0"] * 8, f"wrong operand {k}")
        if policy == "dual":
            wires[k][8:] = ["0"] * 8
    if policy == "dual":
        mac["parameters"].update(MODE_8x8="1", BOTOUTPUT_SELECT="10", TOPOUTPUT_SELECT="10")
    if policy != "auto":
        positions = [location(contract["placement"], i) for i in range(33)]
        require(len(set(positions)) == 33, "overlapping BELs")
        for b, bel in zip([registers[n] for n in bus] + [mac], positions, strict=True):
            b.setdefault("attributes", {})["BEL"] = bel
    return net, mode(mac)


def routed(module, contract, policy, expected_mode):
    settings = module["settings"]
    require(settings["arch.type"] == contract["device"] and settings["arch.package"] == contract["package"]
            and int(settings["route"], 2) == 1 and float(settings["target_freq"]) == 1e12/contract["period_ps"],
            "device or clock target")
    cells = module["cells"]
    def get(kind, pin, bit):
        found = [(name, c) for name, c in cells.items()
                 if c["type"] == kind and c["connections"].get(pin) == [bit]]
        require(len(found) == 1, f"expected one {kind} on {pin} net {bit}")
        return found[0]

    macs = [(n, c) for n, c in cells.items() if c["type"] == "ICESTORM_DSP"]
    require(len(macs) == 1 and mode(macs[0][1]) == expected_mode, "routed mode mismatch")
    mac, hard = macs[0]
    signed, width = expected_mode
    inside = []
    for i, bit in enumerate(pins(module, contract)):
        _, cell = get("SB_IO", "PACKAGE_PIN", bit)
        require(int(cell["parameters"]["PIN_TYPE"], 2) == (1 if i < 18 else 25), "registered IO")
        wire, = cell["connections"]["D_IN_0" if i < 18 else "D_OUT_0"]
        inside.append(wire)
    clock, reset = [get("SB_GB", "USER_SIGNAL_TO_GLOBAL_BUFFER", x) for x in inside[:2]]
    clk, rst = [g[1]["connections"]["GLOBAL_BUFFER_OUTPUT"] for g in (clock, reset)]
    require(len(clk) == len(rst) == 1 and clk != rst, "invalid global clock")
    expected = {"DFF_ENABLE": 1, "LUT_INIT": 2, "CARRY_ENABLE": 0, "ASYNC_SR": 0,
                "SET_NORESET": 0, "CIN_CONST": 0, "CIN_SET": 0, "NEG_CLK": 0}
    regs, signals = [], []
    for i, wire in enumerate(inside[2:]):
        name, c = get("ICESTORM_LC", "I0" if i < 16 else "O", wire)
        conn = {k:v for k,v in c["connections"].items() if v}
        require(set(conn) == {"CLK","SR","I0","O"} and conn["CLK"] == clk and conn["SR"] == rst
                and {k:int(v,2) for k,v in c["parameters"].items()} == expected, "routed register")
        regs.append(name)
        b, = conn["O" if i < 16 else "I0"]
        signals.append(b)
    require(len(set(regs)) == len(set(signals)) == 32, "aliased register")
    if policy != "auto":
        for i, name in enumerate([*regs, mac]):
            require(cells[name]["attributes"]["NEXTPNR_BEL"] == location(contract["placement"], i),
                    f"misplaced {name}")
    pins_in = {}
    for offset, operand in ((0, "A"), (8, "B")):
        for i in range(16 if signed and width == 16 else 8):
            pins_in[f"{operand}_{i}"] = offset + min(i, 7)
    nets = {k:v for k,v in hard["connections"].items() if v}
    require(set(nets) == set(pins_in) | {f"O_{i}" for i in range(32)}, "extra or missing DSP pins")
    for pin, n in pins_in.items():
        require(nets[pin] == [signals[n]], f"source mismatch at {pin}")
    for n, signal in enumerate(signals[16:]):
        require(nets[f"O_{n}"] == [signal], f"capture mismatch at bit {n}")
    return mac, clock[0], {k:regs[i] for k,i in pins_in.items()}, regs[16:]
