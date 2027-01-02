"""Read-only TD divider replay. All data are mounted by replay.py in the offline namespace."""
from collections import Counter
from copy import deepcopy
from dataclasses import dataclass, field
import json
from pathlib import Path
import re
import sys

from frames import check, parse, crc16, crc32
from readback import reject
from trees import connect, edges, endpoints
import check as reference
from predict import predictor
import workloads

BITS = 23
STATES = 1 << BITS
MASK = (1 << STATES) - 1
TERMINAL = 5_999_999
LAMP = "led_dup_3"
ZERO = "_al_n0"


@dataclass
class Block:
    model: str
    xyz: tuple
    attrs: dict
    pins: dict = field(default_factory=dict)
    tables: dict = field(default_factory=dict)
    addresses: dict = field(default_factory=dict)


def netlist(text):
    rows, clocks, nets = endpoints(text, True)
    connect(rows, clocks)
    cells = {}
    for chunk in text.split("\n\tinstance ")[1:]:
        body = chunk.split("\n\t}")[0]
        name = body.splitlines()[0].strip()
        location, = re.findall(r"location x(\d+)y(\d+)_(\d+);", body)
        model, = re.findall(r"model (\w+);", body)
        items = re.findall(r"^\s+(\w+)[:=](.+)$", body, re.M)
        check(name not in cells and len(dict(items)) == len(items), "ambiguous cell")
        cells[name] = Block(model, tuple(map(int, location)), dict(items))

    check(len(nets) == text.count("\n\tnet ") == 64, "net inventory")
    for name, body in nets.items():
        links = edges(body)
        sources = {a for a, _ in links}
        sinks = {b for _, b in links}
        routed = {node for node in sources | sinks if ".slice[" in node or ".pad[" in node}
        ports = re.findall(r"^\s*([^,\s]+), (\w+(?:\[\d+\])?), \[(\d+),(\d+)\] ;$", body, re.M)
        if not links:
            check(sorted(p for _, p, _, _ in ports) == ["fci", "fco"], "dedicated link")
        for ident, pin, x, y in ports:
            cell = cells[ident]
            a, b, z = cell.xyz
            check((int(x), int(y)) == (a, b) and pin not in cell.pins, "terminal location")
            cell.pins[pin] = name
            if pin in ("fci", "fco"):
                check(not links, "routed carry")
                continue
            if name == "clk_dup_1" and pin == "di":
                check(f"x{x}y{y}.inck_{z}" in sources - sinks, "clock source")
                continue
            kind = "pad" if cell.model == "iol" else "slice"
            node = f"x{x}y{y}.{kind}[{z}].{pin}"
            outgoing = pin.startswith(("q", "f", "di"))
            check(node in (sources - sinks if outgoing else sinks - sources), "terminal direction")
            routed.remove(node)
        check(not routed, "omitted route terminal")
    return cells


def read(design, locate, fields):
    text = Path("/"+design+".pnl").read_text()
    raw = Path("/"+design+".bit").read_bytes()
    cells, summary = project(text, parse(raw, design), locate, fields, design)
    return cells, raw, summary


def project(text, image, locate, fields, design="target"):
    """Bind image words to a known placed plan, independently of the image producer."""
    cells = netlist(text)
    expected = dict(mslices=11 if design == "hand" else 10, lslices=10)
    sites = workloads.parse(text.replace("16'H", "16'h"), expected, "yadan_blink")
    origin = locate("x1y56z0")[0]
    occupied = set()
    types = Counter()
    for cell in cells.values():
        if cell.model not in ("lslice", "mslice"):
            continue
        x, y, z = cell.xyz
        base = f"x{x}y{y}z"
        mode, declared = sites[base+str(z)]
        shift = locate(base+"0")[0] - origin
        for key, value in declared.items():
            if cell.model == "mslice" and key == "F0":
                rows = locate(base+str(z))
            else:
                rows = [p+shift for p in fields[f"z{z}_{key}"]]
            check(occupied.isdisjoint(rows), "aliased LUT")
            occupied.update(rows)
            cell.addresses[key] = rows
            cell.tables[key] = workloads.truth(image, rows)
            check(cell.tables[key] == value, "declaration differs from image")
            types[mode] += 1
    check(types == {"RIPPLE": 24, "LOGIC": 24 if design == "hand" else 27}, "table inventory")
    return cells, dict(tables=types, bits=len(occupied), frames=len(image),
                       terminals=sum(len(c.pins) for c in cells.values()))


def chain(cells):
    """Order by FCO→FCI nets, not generated names or the file order."""
    blocks = [c for c in cells.values() if c.attrs.get("MODE") == "RIPPLE"]
    check(len(blocks) == 6, "ripple inventory")
    result = []
    link = None
    while blocks:
        candidates = [c for c in blocks if c.pins.get("fci") == link]
        check(len(candidates) == 1, "carry predecessor")
        cell = candidates[0]
        blocks.remove(cell)
        x, y, z = cell.xyz
        if result:
            px, py, pz = result[-1].xyz
            check((x, y, z) == (px, py + int(pz == 3), 5-pz), "carry adjacency")
        else:
            check(z == 2, "entry site")
        check(cell.model == "lslice" and len(cell.tables) == 4, "ripple site")
        for i in (0, 1):
            check(cell.attrs[f"DEMUX{i}"] == "E" and cell.attrs[f"LSFMUX{i}"] ==
                  cell.attrs[f"LSFXMUX{i}"] == "SUM", "ripple output")
        zero = {"c[0]", "c[1]", "d[1]", "e[1]"} | ({"d[0]", "e[0]"} if result else {"a[0]"})
        check({pin for pin, net in cell.pins.items() if net == ZERO} == zero, "ripple ties")
        if not result:
            check(cell.pins.keys().isdisjoint({"f[0]", "fx[0]", "d[0]", "e[0]"}), "entry pins")
        result.append(cell)
        link = cell.pins.get("fco")
        check(bool(link) == bool(blocks), "carry exit")
    return result


def states(cells, bus, release, init=0):
    local = f"{release}[1]"
    reset_low = bus == "phase"
    pads = {cell.attrs["LOCATION"]: cell for cell in cells.values() if cell.model == "iol"}
    check(pads["P34"].pins == {"di": "clk_dup_1"} and pads["P50"].pins == {"di": "key_n_dup_1"},
          "input pads")
    pad = pads["P23"]
    check(dict(DO_DFFMODE="FF", DO_REGSET="RESET", OUTCEMUX="CE", OUTSCLKMUX="CLK",
               OUTRSTMUX="INV" if reset_low else "RST", SRMODE="ASYNC").items() <= pad.attrs.items()
          and pad.pins["rst"] == local and pad.pins["osclk"] == "clk_dup_1", "pad controls")
    regs = {}
    for cell in cells.values():
        for i in (0, 1):
            signal = cell.pins.get(f"q[{i}]")
            if signal is None:
                continue
            sync = signal.startswith(release+"[")
            check(dict(CEMUX="1", CLKMUX="CLK", DFFMODE="FF", SRMODE="ASYNC",
                       SRMUX="INV" if reset_low or sync else "SR").items() <= cell.attrs.items()
                  and cell.pins["clk"] == "clk_dup_1"
                  and cell.pins["sr"] == ("key_n_dup_1" if sync else local), "register controls")
            preset = sync and not reset_low
            if signal.startswith(bus+"["):
                preset = init >> int(signal[len(bus)+1:-1]) & 1
            check(cell.attrs[f"REG{i}_REGSET"] == ("SET" if preset else "RESET"),
                  "reset value")
            selector = cell.attrs[f"REG{i}_SD"]
            check(signal not in regs and selector in ("MI", "F"), "register selection")
            regs[signal] = cell, i, selector
    check(set(regs) == {f"{bus}[{i}]" for i in range(BITS)} | {LAMP, release+"[0]", local}, "registers")
    return pad, regs


def vector(bit):
    # Truth plane n holds bit n of every input count, low count first.
    if bit < 3:
        pattern = bytes([(0xaa, 0xcc, 0xf0)[bit]])
    else:
        run = 1 << (bit-3)
        pattern = bytes(run) + b"\xff"*run
    return int.from_bytes(pattern * (STATES//8//len(pattern)), "little")


INPUT = [vector(i) for i in range(BITS)]


# A right shift reads plane[count+1]; the zero introduced at the top is wraparound.
def expected(terminal):
    clear = ~(1 << terminal)
    return [(plane >> 1) & clear for plane in INPUT]


def lut(table, args):
    """Shannon expansion; an omitted input is legal only if its cofactors agree."""
    if table == 0:
        return 0
    width = 1 << len(args)
    if table == (1 << width)-1:
        return MASK
    half = width // 2
    low, high = table & ((1 << half)-1), table >> half
    false = lut(low, args[:-1])
    if low == high:
        return false
    check(args[-1] is not None, "unbound active truth input")
    return false ^ (args[-1] & (false ^ lut(high, args[:-1])))


def replay(cells, bus, release, signature, lamp, terminal=TERMINAL, init=0):
    pad, regs = states(cells, bus, release, init)
    nets = {f"{bus}[{i}]": plane for i, plane in enumerate(INPUT)}
    nets.update({ZERO: 0, LAMP: MASK if lamp else 0})
    stages = chain(cells)
    check([c.tables for c in stages] == signature, "unrecognized carry signature")
    # Only this calibrated increment pattern is supported. It seeds the
    # carry from bit 0; bit 0's actual sum is a separate M table.
    for index, cell in enumerate(stages):
        pins = cell.pins
        carry = nets[pins["fci"]] if index else nets[pins["b[0]"]]
        for lane in ((0, 1) if index else (1,)):
            for source, sink in (("a", "f"), ("b", "fx")):
                arg = nets[pins[f"{source}[{lane}]"]]
                nets[pins[f"{sink}[{lane}]"]] = arg ^ carry
                carry &= arg
        if "fco" in pins:
            nets[pins["fco"]] = carry

    pending = [(name, i) for name, cell in cells.items() if cell.attrs.get("MODE") == "LOGIC"
               for i in (0, 1) if f"F{i}" in cell.tables]
    values = {}
    while pending:
        before = len(pending)
        for name, i in pending.copy():
            cell = cells[name]
            table = cell.tables[f"F{i}"]
            pins = "abcd"
            if cell.model == "lslice":
                check(cell.attrs[f"LSFMUX{i}"] == "FUNC5", "L output selection")
                table |= cell.tables[f"G{i}"] << 16
                pins += "e"
            inputs = [cell.pins.get(f"{pin}[{i}]") for pin in pins]
            if any(n is not None and n not in nets for n in inputs):
                continue
            result = lut(table, [nets.get(n) for n in inputs])
            values[cell.xyz, i] = result
            output = cell.pins.get(f"f[{i}]")
            if output is not None:
                check(output not in nets, "multiple drivers")
                nets[output] = result
            pending.remove((name, i))
        check(len(pending) < before, "unresolved LUT dependency")

    def sample(signal):
        cell, i, src = regs[signal]
        if src == "MI":
            return nets[cell.pins[f"mi[{i}]"]]
        return values[cell.xyz, i]

    following = [sample(f"{bus}[{i}]") for i in range(BITS)]
    enable = nets[pad.pins["ce"]]
    data = nets[pad.pins["do[0]"]]
    pad_next = (enable & data) | (~enable & nets[LAMP])
    errors = {}
    for n, (got, want) in enumerate(zip(following, expected(terminal), strict=True)):
        errors[f"count[{n}]"] = got ^ want
    errors["enable"] = enable ^ (1 << terminal)
    errors["internal"] = sample(LAMP) ^ nets[LAMP] ^ (1 << terminal)
    errors["pad"] = pad_next ^ nets[LAMP] ^ (1 << terminal)
    return {name: (v & -v).bit_length()-1 for name, v in errors.items() if v}


def corrupt(raw, addresses):
    # Fault injection only. Keep the modified bytes in memory and require
    # successful parsing of every frame plus both independent file checks.
    header, _, body = raw.partition(b"\n\n")
    blocks = []
    pos = 0
    while pos < len(body):
        start = pos + 2
        pos = start + int.from_bytes(body[pos:start], "big")//8
        blocks.append(bytearray(body[start:pos]))
    for address in addresses:
        frame, bit = divmod(address, 3904)
        part = blocks[13+frame]
        part[bit//8] ^= 128 >> (bit % 8)
        prefix = blocks[12] if frame == 0 else b""
        part[488:490] = crc16(prefix + part[:488]).to_bytes(2, "big")
    transfer = b"".join((8*len(b)).to_bytes(2, "big")+b for b in blocks)
    for label, data in ((b"Bitstream CRC", b"".join(blocks)), (b"Transfer CRC", transfer)):
        header = re.sub(rb"(?<=# "+label+rb": )[01]{32}", f"{crc32(data):032b}"[::-1].encode(), header)
    return parse(header + b"\n\n" + transfer, "yadan_blink")


def faults(original, raw, signature):
    results = {}
    stages = chain(original)
    check(stages[0].tables != stages[1].tables and all(s.tables == stages[1].tables for s in stages[2:]),
          "first-stage signature")
    broken = deepcopy(original)
    del chain(broken)[1].pins["fci"]
    results["lost_wire"] = reject("carry predecessor", chain, broken)
    broken = deepcopy(original)
    stage = chain(broken)[-1]
    stage.tables["F0"] = workloads.truth(corrupt(raw, stage.addresses["F0"][:1]), stage.addresses["F0"])
    results["carry_crc_valid"] = reject("unrecognized carry signature", replay,
                                        broken, "count", "xumi$sys$release", signature, 0)

    for case, bad, first in (("swap_inputs", "count[1]", 2), ("swap_outputs", "count[1]", 1),
                             ("invert_low", "count[0]", 0), ("early_tick", "enable", TERMINAL-1),
                             ("no_top_clear", "count[22]", TERMINAL), ("pad_ce", "pad", TERMINAL),
                             ("pad_data", "pad", TERMINAL)):
        broken = deepcopy(original)
        pad, regs = states(broken, "count", "xumi$sys$release")
        if case.startswith("swap"):
            ports = chain(broken)[0].pins
            a, b = ("a[1]", "b[1]") if case == "swap_inputs" else ("f[1]", "fx[1]")
            ports[a], ports[b] = ports[b], ports[a]
        elif case == "invert_low":
            cell, i, _ = regs["count[0]"]
            key = f"F{i}"
            mutated = corrupt(raw, cell.addresses[key])
            cell.tables[key] = workloads.truth(mutated, cell.addresses[key])
        elif case == "early_tick":
            # In the comparator, flip the least significant count input.
            comp, = [c for c in broken.values() if c.pins.get("a[0]") == "count[0]"]
            rows = comp.addresses["G0"]
            mutated = corrupt(raw, [rows[14], rows[15]])
            comp.tables["G0"] = workloads.truth(mutated, rows)
        elif case == "no_top_clear":
            cell, i, _ = regs["count[22]"]
            cell.pins[f"c[{i}]"] = ZERO
        elif case == "pad_ce":
            pad.pins["ce"] = ZERO
        else:
            pad.pins["do[0]"] = LAMP
        errors = replay(broken, "count", "xumi$sys$release", signature, 0)
        check(errors.get(bad) == first, "wrong first mismatch: "+case)
        results[case] = errors
    return results


def main():
    fields = json.loads(Path("/fields.json").read_bytes())
    locate = predictor(reference.pads(Path("/package/td.log").read_text(errors="replace")))
    report = dict(python=sys.version.split()[0], board="not_run", timing="not_checked")
    for design, bus, reset in (("hand", "phase", "released"), ("target", "count", "xumi$sys$release")):
        cells, raw, summary = read(design, locate, fields)
        stages = chain(cells)
        if design == "hand":
            signature = [c.tables for c in stages]
            column = stages[0].xyz[0]
        else:
            check(stages[0].xyz[0] != column, "same carry column")
        _, regs = states(cells, bus, reset)
        selected = [i for i in range(BITS) if regs[f"{bus}[{i}]"][2] == "F"]
        check(selected == [0]+[i for i in range(BITS) if (TERMINAL+1) >> i & 1], "register data muxes")
        for lamp in (0, 1):
            check(not replay(cells, bus, reset, signature, lamp), design+" transition")
        report[design] = dict(summary, segments=len(stages), links=len(stages)-1,
                              direct=23-len(selected), via_table=selected, states=2*STATES, mismatches=0)
    report["faults"] = faults(cells, raw, signature)
    restored, again, _ = read("target", locate, fields)
    check(again == raw and restored == cells, "input recovery")
    for lamp in (0, 1):
        check(not replay(restored, bus, reset, signature, lamp), "restored transition")
    report["restored"] = True
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
