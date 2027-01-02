"""Read one anonymous projection and its restricted, truth-free architecture."""
from collections import Counter
from copy import deepcopy
import json
from pathlib import Path
import re

from decode import payload, FRAME_BITS, WIDTH, PACKET
from frames import check, Difference, crc16
from machine import KEY, RX, TX, OPEN, ONE, ZERO, Register, run

CLOCK = "@clk"


class Readback:
    def __init__(self, arch, data, *, projection=True):
        self.arch = arch
        self.data = data
        self.used = set()
        self.ports = arch["ports"]
        self.alias = {self.ports["P34"]["clock"]: CLOCK, self.ports["P50"]["input"]: KEY,
                      self.ports["P54"]["input"]: RX}
        self.roots = {}
        self.pins = {}
        self.constants = {}
        self.input_routes = {}
        self.routes()
        self.functions = {}
        self.tables()
        self.registers = {}
        self.states()
        check(set(self.constants) == {self.roots[w] for w in self.input_routes}, "unused local constant")
        check(self.pins.keys() == self.roots.keys(), "unused or lost input")
        if projection:
            check(sum(self.bit(p) for p in self.used) == sum(v.bit_count() for v in data), "unaccounted one")

    def bit(self, n):
        check(0 <= n < len(self.data)*8, "address")
        return self.data[n//8] >> (7-n%8) & 1

    def active(self, ws):
        return all(self.bit(p) == value for p, value in ws)

    def claim(self, ws, message):
        check(self.active(ws), message)
        self.used.update(p for p, _ in ws)

    def routes(self):
        sources, sinks = set(), set()
        for site in self.arch["resources"]:
            wire = site["wire"]
            check(wire not in sources|sinks, "repeated site terminal")
            if site["role"] == "fixed":
                if site["table"]:
                    word = {self.bit(p) for p in site["table"]}
                    check(len(word) == 1, "nonconstant auxiliary table")
                    self.constants[wire] = ONE if word.pop() else ZERO
                    self.used.update(site["table"])
                else:
                    self.alias[wire] = ZERO
            (sinks if site["role"] == "output" else sources).add(wire)
            self.claim(site["controls"], "pad setting")
        incoming = {}
        counts = Counter()
        for sw in self.arch["switches"]:
            if not self.active(sw["controls"]):
                continue
            dst = sw["dst"]
            check(dst not in incoming and dst not in sources, "ambiguous wire")
            incoming[dst] = sw["src"]
            self.used.update(p for p, _ in sw["controls"])
            counts.update(sw["claims"])
        check(counts == self.arch["pools"], "borrowed tables")
        touched = set()
        for receiver in sinks:
            n = receiver
            seen = set()
            path = []
            while n not in sources:
                check(n not in seen, "combinational wire cycle")
                check(n in incoming, "unresolved receiver")
                seen.add(n)
                path.append(n)
                n = incoming[n]
            touched.update(seen)
            self.roots[receiver] = self.alias.get(n, n)
            if n in self.constants:
                self.input_routes[receiver] = path
        check(touched == incoming.keys() and len(set(self.roots.values())) == len(sources), "unused conductor")
        check(all(path for path in self.input_routes.values()), "unrouted local constant")
        self.switches = len(touched)
        self.borrowed = sum(counts.values())

    def source(self, pin):
        if "_pad[" in pin:
            wire = self.ports["P52"][pin.split(".")[1]]
        else:
            tile, z, role, lane = re.fullmatch(r"(x\d+y\d+)_slice\[(\d)\]\.(\w+)(?:\[(\d)\])?", pin).groups()
            if lane is not None:
                wire = f"{tile}_{role}{2*int(z)+int(lane)}"
            else:
                wire = tile+"_"+role+("_s" if role in ("clk", "ce") else "")+z
        check(self.pins.setdefault(wire, pin) == pin, "two pins at one conductor")
        return self.roots[wire]

    def tables(self):
        for spec in self.arch["tables"]:
            self.claim(spec["controls"], "table mode")
            kind = spec["kind"]
            bits = [self.bit(p) for p in spec["rows"]]
            check(self.used.isdisjoint(spec["rows"]), "overlapping table")
            self.used.update(spec["rows"])
            inputs = spec["inputs"]
            sources = [self.source(pin) for pin in inputs]
            if kind == "M_FX":
                check(len(inputs) == 9 and sources[:4] == sources[4:8], "dual table addresses")
                truth = [bits[16 + ((i >> 4) & 15) if i & 256 else i & 15] for i in range(512)]
            else:
                # An empty physical address pin cannot be tied to an
                # assumed level: both values must select the same truth.
                address = "abcde" if kind == "L_F" else "abcd"
                axes = [address.index(pin.split(".")[1][0]) for pin in inputs]
                by_index = {}
                for r, value in enumerate(bits):
                    i = sum((r >> axis & 1) << j for j, axis in enumerate(axes))
                    check(by_index.setdefault(i, value) == value, "unbound LUT input")
                truth = [by_index[i] for i in range(1 << len(inputs))]
            check(spec["output"] not in self.functions, "duplicate function")
            self.functions[spec["output"]] = sources, truth

    def states(self):
        self.selectors = Counter()
        for state in [*self.arch["states"], self.arch["pad"]]:
            output = state.get("q", TX)
            controls = {}
            for key, alternatives in state["fields"].items():
                active = [k for k, words in alternatives.items() if self.active(words)]
                check(len(active) == 1, "ambiguous or missing register code")
                controls[key] = active[0]
                self.claim(alternatives[active[0]], "register code")
            check(controls["CLKMUX"] == "CLK" and self.source(state["clk"]) == CLOCK, "clock path")
            reset = self.source(state["sr"])
            check(controls["SRMODE"] == "ASYNC" and controls["SRMUX"] ==
                  ("RST" if output == TX else "INV" if reset == KEY else "SR"), "reset path")
            if controls["CEMUX"] == "1":
                check(not state["ce"], "unexpected CE path")
                gate = ONE
            else:
                check(controls["CEMUX"] == "CE" and state["ce"], "enable")
                gate = self.source(state["ce"])
            if output == TX:
                check(controls["DFFMODE"] == "FF", "pad register")
                data = self.source(state["data"])
            else:
                selector = controls["SD"]
                self.selectors[selector] += 1
                if selector == "MI":
                    # The same codebook also covers the original absent
                    # input. Derive the physical lane from Q, never a net name.
                    tile, lane = output.rsplit("_q", 1)
                    pin = f"{tile}_slice[{int(lane)//2}].mi[{int(lane)%2}]"
                    wire = tile+"_mi"+lane
                    if state["mi"]:
                        check(state["mi"] == pin, "MI lane")
                        data = self.source(pin)
                    elif wire in self.roots:
                        check(wire in self.input_routes, "undocumented local input")
                        data = self.constants[self.source(pin)]
                    else:
                        data = OPEN
                else:
                    data = state[selector.lower()]
                    check(data in self.functions, "unbound local output")
            check(output not in self.registers, "double register")
            self.registers[output] = Register(data, reset, int(controls["REGSET"] == "SET"), gate)

    def result(self):
        return dict(written=len(self.used), ones=sum(self.bit(p) for p in self.used),
                    switches=self.switches, receivers=len(self.roots), nets=len(set(self.roots.values())),
                    borrowed=self.borrowed, functions=len(self.functions), registers=len(self.registers),
                    data_inputs=self.selectors, auxiliary_luts=len(self.constants),
                    auxiliary_hops=[len(path) for path in self.input_routes.values()],
                    missing_mi=sum(r.data == OPEN for r in self.registers.values()))


def flipped(raw, address):
    frame, bit = divmod(address, FRAME_BITS)
    offset = 8 + frame*PACKET
    data = bytearray(raw)
    data[offset+bit//8] ^= 128 >> (bit % 8)
    prefix = data[2:6] if frame == 0 else b""
    end = offset + WIDTH
    data[end:end+2] = crc16(prefix+data[offset:end]).to_bytes(2, "big")
    return data


def faults(arch, raw, read):
    rejected = Counter()

    def reject(label, reason, model=arch, address=None):
        data = read.data if address is None else payload(flipped(raw, address))
        try:
            Readback(model, data)
        except Difference as error:
            check(str(error) == reason, label+": "+str(error))
            rejected[label] += 1
        else:
            raise Difference("missed "+label)

    duplicate = deepcopy(arch)
    duplicate["switches"].append(duplicate["switches"][0])
    reject("duplicate", "ambiguous wire", duplicate)
    alias = deepcopy(arch)
    sr = next(q["fields"]["SRMUX"] for q in alias["states"] if len(q["fields"]["SRMUX"]["SR"]) == 3)
    sr["0"] = sr["SR"]
    reject("disabled_reset_alias", "ambiguous or missing register code", alias)
    for item in arch["switches"]:
        if item["claims"]:
            reject("borrowed", "borrowed tables", address=item["controls"][0][0])
    upstream = {s["dst"]: s for s in arch["switches"]}
    for label, signal in (("clock", CLOCK), ("RX", RX), ("reset", KEY)):
        wire = next(s for s, root in read.roots.items() if root == signal)
        path = []
        while wire in upstream:
            edge = upstream[wire]
            if edge["controls"]:
                path.append(edge)
            wire = edge["src"]
        reject(label, "unresolved receiver", address=path[-1]["controls"][0][0])
    changed = deepcopy(arch)
    first = next(v for v in changed["tables"] if v["kind"] == "M_FX")
    first["inputs"][0], first["inputs"][1] = first["inputs"][1], first["inputs"][0]
    reject("miswired", "dual table addresses", changed)
    unbound = next(v for v in arch["tables"] if v["kind"] == "M_F" and len(v["inputs"]) < 4)
    reject("missing_cofactor", "unbound LUT input", address=unbound["rows"][0])
    if read.constants:
        cells = [s for s in arch["resources"] if s["table"]]
        check(len(cells) == 1 and len(read.roots) == 461, "auxiliary topology")
        for addr in cells[0]["table"]:
            reject("auxiliary_truth", "nonconstant auxiliary table", address=addr)
        for dst in next(iter(read.input_routes.values())):
            switch = upstream[dst]
            if switch["controls"]:
                reject("auxiliary_route", "unresolved receiver", address=switch["controls"][0][0])
            else:
                removed = deepcopy(arch)
                removed["switches"].remove(switch)
                reject("auxiliary_route", "unresolved receiver", removed)
    return rejected


def main():
    arch = json.loads(Path("/architecture.json").read_bytes())
    raw = Path("/image.bit").read_bytes()
    graph = Readback(arch, payload(raw))
    result = graph.result()
    result["faults"] = faults(arch, raw, graph)
    result["readback"] = run(graph.registers, graph.functions)
    if result["missing_mi"]:
        result["conditional_on_high"] = run(graph.registers, graph.functions, open_input=1)
        check(result["missing_mi"] == 1 and result["readback"]["unknown"] == 2500 and
              result["readback"]["first_unknown"]["tick"] == 109757, "unknown propagation")
    if graph.constants:
        check(result["missing_mi"] == 0, "missing explicit input")
        low = raw
        for addr in next(s["table"] for s in arch["resources"] if s["table"]):
            low = flipped(low, addr)
        low_graph = Readback(arch, payload(low))
        first = run(low_graph.registers, low_graph.functions, first_only=True)
        check(first["tick"] == 109757 and first["actual"] == 0, "auxiliary low")
        result["auxiliary_low"] = first
    trial = result.get("conditional_on_high", result["readback"])
    check(not trial["wrong"] and not trial["unknown"] and trial["words"] ==
          "00 00 01 E1 02 00 00 00".split(), "serial output")
    result["complete"] = not result["missing_mi"]
    restored = Readback(arch, payload(Path("/image.bit").read_bytes()))
    check(restored.result() == graph.result() and restored.registers == graph.registers
          and restored.functions == graph.functions and restored.roots == graph.roots, "recovery")
    if graph.constants:
        check(run(restored.registers, restored.functions) == result["readback"], "restored replay")
    result["restored"] = True
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
