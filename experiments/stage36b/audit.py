"""Read ECP5 mapping parameters and connections independently of the pin trace."""
from collections import Counter
from itertools import product

from . import palette


def require(ok, message):
    if not ok:
        raise ValueError(message)


def verify_enable(lookup, ports, net, channel, address=None):
    """Evaluate a single enable cone. Require the exact Boolean write condition."""
    entries = range(16) if address is not None else [None]
    for edit, rst, mask, slot in product(range(2), range(2), range(8), entries):
        values = {"0": 0, "1": 1, ports["edit"][0]: edit, ports["rst"][0]: rst}
        values.update({bit: (mask >> i) & 1 for i, bit in enumerate(ports["channels"])})
        if slot is not None:
            values.update({bit: (slot >> i) & 1 for i, bit in enumerate(ports["entry"])})

        def value(wire):
            if wire not in values:
                cell = lookup[wire]
                index = sum(value(cell["connections"][k][0]) << i for i, k in enumerate("ABCD"))
                values[wire] = (int(cell["parameters"]["INIT"], 2) >> index) & 1
            return values[wire]

        expected = edit and not rst and bool(mask & (1 << channel)) and slot == address
        require(value(net) == expected, f"write enable {channel}: {edit} {rst} {mask} {slot}")


def banks(top):
    ports = {key: port["bits"] for key, port in top["ports"].items()}
    used = {}
    lookup = {c["connections"]["Z"][0]: c for c in top["cells"].values() if c["type"] == "LUT4"}
    for cell in top["cells"].values():
        if cell["type"] != "TRELLIS_DPR16X4":
            continue
        pins, params = cell["connections"], cell["parameters"]
        require(params["WCKMUX"] == "WCK" and params["WREMUX"] == "WRE", "inverted memory control")
        require(pins["WCK"] == ports["clk"] and pins["WAD"] == ports["entry"]
                and pins["RAD"] == ports["index"], "incorrect clock or address")
        channel = ports["preview"].index(pins["DO"][0]) // 4
        group = slice(4*channel, 4*channel+4)
        require(channel not in used and pins["DO"] == ports["preview"][group]
                and pins["DI"] == ports["color"][group], "incorrect lane")
        verify_enable(lookup, ports, pins["WRE"][0], channel)
        used[channel] = cell
    require(used.keys() == {0, 1, 2}, "missing color bank")
    return used


def dpr_words(top):
    init = [0]*16
    for channel, cell in banks(top).items():
        bits = cell["parameters"]["INITVAL"]
        require(len(bits) == 64 and set(bits) <= {"0", "1"}, "incomplete INITVAL")
        for i in range(16):
            init[i] |= (int(bits, 2) >> (4*i) & 15) << (4*channel)
    return init


def ff_words(top, names):
    """Gate RTLIL expands each word. Match the FF Q alias, not its auto-generated name."""
    ports = {key: port["bits"] for key, port in top["ports"].items()}
    state = {c["connections"]["Q"][0]: c for c in top["cells"].values() if c["type"] == "TRELLIS_FF"}
    lookup = {c["connections"]["Z"][0]: c for c in top["cells"].values() if c["type"] == "LUT4"}
    seen = set()
    checked = set()
    words = []
    for i, name in enumerate(names):
        word = 0
        for j, net in enumerate(top["netnames"]["lookup."+name]["bits"]):
            cell = state[net]
            pins, params = cell["connections"], cell["parameters"]
            require(net not in seen and pins["CLK"] == ports["clk"] and pins["DI"] == [ports["color"][j]]
                    and pins["LSR"] == ["0"] and params["CLKMUX"] == "CLK" and params["CEMUX"] == "CE",
                    f"wrong storage FF {i} bit {j}")
            key = (pins["CE"][0], j//4, i)
            if key not in checked:
                verify_enable(lookup, ports, *key)
                checked.add(key)
            seen.add(net)
            word |= {"RESET": 0, "SET": 1}[params["REGSET"]] << j
        words.append(word)
    require(len(seen) == 192, "incomplete storage FFs")
    return words


def audit(top, alt, names=None):
    cells = Counter(c["type"] for c in top["cells"].values() if c["type"] != "$scopeinfo")
    if names is not None:
        require(set(cells) == {"TRELLIS_FF", "LUT4", "PFUMX", "L6MUX21"} and cells["TRELLIS_FF"] == 205,
                f"unexpected gate mapping {cells}")
        actual = ff_words(top, names)
    else:
        require(cells == dict(TRELLIS_DPR16X4=3, TRELLIS_FF=13, LUT4=3), f"unexpected mapping {cells}")
        actual = dpr_words(top)
    for i, (old, new) in enumerate(zip(palette(alt), actual, strict=True)):
        require(old == new, f"initial word {i}: expected {old:03x}, got {new:03x}")
    return dict(cells=dict(cells), recovered=[f"{v:03x}" for v in actual])


def expected_trace(rows, mapped):
    def word(value, n):
        if value is None:
            # The source only guarantees the FF outputs after synchronous reset.
            return ("0" if mapped else "x")*n
        return f"{value:0{n}x}"

    return [f"{out['preview']:03x} {word(out['valid'], 1)} {word(out['rgb'], 3)}"
            for row in rows for out in [row["expect"]]]


def compare(text, rows, mapped):
    expected = expected_trace(rows, mapped)
    got = text.splitlines()
    require(len(got) == len(expected), f"trace length {len(got)}")
    return [dict(event=i, expected=e, got=g) for i, (e, g) in enumerate(zip(expected, got), 1) if e != g]
