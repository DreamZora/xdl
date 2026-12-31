"""Extract one simultaneous D evaluation from the flattened Xumi Verilog."""
from graphlib import TopologicalSorter
from operator import and_, or_, xor

from xumi_tools.coverage import require

TOP = "RestartMeter"
DATA = ("offer", "take", "tx_restart", "rx_restart")
CLOCKS = ("tx_clk", "rx_clk")
RESETS = ("tx_rst", "rx_rst")
LEVEL = ("ready", "pending", "tx_busy", "rx_busy")
PORTS = dict.fromkeys(DATA + CLOCKS + RESETS + LEVEL, 1) | dict(queued=2, sent=3, received=3)
# One entry per register bit. Within each domain use the actual checked clock pin.
NAMES = ["queue.count"] * 2 + ["link." + name for name in
    ("req", "xumi$arrived$meta", "arrived", "ack", "xumi$confirmed$meta", "confirmed")]
OWNERS = "TTTRRRTT"
for side in ("tx", "rx"):
    NAMES += ["fence." + name for name in (
        side+"_request", side+"_retry", side+"_response", "xumi$"+side+"_peer$meta",
        side+"_peer", "xumi$"+side+"_confirmed$meta", side+"_confirmed")]
    OWNERS += side[0].upper()*7
WIDTH = len(NAMES)
NAMES += ["accepted"] * 3 + ["delivered"] * 3
OWNERS += "TTTRRR"
REQUEST, ARRIVED, ACK, CONFIRMED = 2, 4, 5, 7
LINK = 0b111111 << REQUEST
FENCE = ((1 << WIDTH) - 1) & ~255

# A bit in a column corresponds to a complete choice of inputs and local counters.
# Its index is offer + 2*take + 4*tx_restart + 8*rx_restart + 16*sent + 128*received.
CHOICES = range(16)
MASK = (1 << 16) - 1
ONES = (1 << 1024) - 1
REPEAT = ONES // MASK
COLS = [sum(1 << j for j in range(1024) if (j >> i) & 1) for i in range(10)]


def increment(start):
    return [sum(1 << j for j in range(1024) if ((j >> start) + 1) >> i & 1) for i in range(3)]


INC = [increment(4), increment(7)]
GATES = {"$_MUX_": ("ABS", lambda a, b, s: a ^ ((a ^ b) & s)),
         "$_NOT_": ("A", lambda a: ONES ^ a),
         "$_XOR_": ("AB", xor), "$_AND_": ("AB", and_), "$_OR_": ("AB", or_)}


class Circuit:
    def __init__(self, module):
        ports = module["ports"]
        require(ports.keys() == PORTS.keys(), "unexpected interface")
        for name, width in PORTS.items():
            direction = "input" if name in DATA + CLOCKS + RESETS else "output"
            require(ports[name]["direction"] == direction and len(ports[name]["bits"]) == width, name)
        wires = module["netnames"]
        self.q = [net for k in dict.fromkeys(NAMES) for net in wires[k]["bits"]]
        require(len(set(self.q)) == len(self.q) == len(NAMES), "missing or aliased Q")
        for index, name in enumerate(NAMES):
            require(wires[name]["bits"][index - NAMES.index(name)] == self.q[index], name)
        for out, number in [("sent", WIDTH), ("received", WIDTH+3), ("queued", 0)]:
            require(ports[out]["bits"] == self.q[number:number+PORTS[out]], out)
        pins = {k: v["bits"][0] for k, v in ports.items()}
        self.pins = pins
        self.masks = [sum(1 << i for i, tag in enumerate(OWNERS[:WIDTH]) if tag == owner)
                      for owner in ("T", "R")]
        self.inputs = dict(zip((pins[k] for k in DATA), COLS[:4], strict=True))
        # Both cold resets are deasserted during the search.
        known = list(self.inputs) + [pins[k] for k in RESETS] + self.q
        clocks = [pins[k] for k in CLOCKS]
        require(len(set(known+clocks)) == len(known)+2, "aliased input or clock")
        self.inputs.update({pins[k]: 0 for k in RESETS})
        self.inputs.update({"0": 0, "1": ONES})
        known.extend(["0", "1"])
        self.inputs.update(dict(zip(self.q[WIDTH:], COLS[4:], strict=True)))
        graph, gates, regs = {}, {}, {}
        for cell in module["cells"].values():
            op, where = cell["type"], cell["connections"]
            if op == "$scopeinfo" and not where:
                continue
            require(all(len(p) == 1 and (type(p[0]) is int or p[0] in ("0", "1")) for p in where.values()), "non-scalar net")
            bits = {k: b[0] for k, b in where.items()}
            if op == "$_DFF_P_":
                q = bits["Q"]
                require(q in self.q and q not in regs and where.keys() == set("CDQ"), "unexpected state")
                require(bits["C"] == clocks[OWNERS[self.q.index(q)] == "R"], "wrong active clock")
                regs[q] = bits["D"]
            else:
                require(op in GATES, op)
                inputs, function = GATES[op]
                y = bits["Y"]
                require(where.keys() == set(inputs+"Y") and y not in graph and y not in known+clocks, "bad gate")
                graph[y] = tuple(bits[x] for x in inputs)
                gates[y] = function
        require(regs.keys() == set(self.q), "unaccounted register")
        self.d = [regs[q] for q in self.q]
        # Clock pins are absent from known, so a combinational clock use is rejected.
        self.program = []
        resolved = set(known)
        for y in TopologicalSorter(graph).static_order():
            if y in graph:
                self.program.append((y, gates[y], graph[y]))
                resolved.add(y)
            require(y in resolved, "unknown or clock used as data")
        require(set(self.d).issubset(resolved) and all(pins[k] in resolved for k in LEVEL), "unknown pin")

    def evaluate(self, state):
        values = self.inputs.copy()
        for i, q in enumerate(self.q[:WIDTH]):
            values[q] = ONES if state >> i & 1 else 0
        for y, operation, args in self.program:
            values[y] = operation(*(values[a] for a in args))
        d = [values[net] for net in self.d]
        outputs = [values[self.pins[name]] for name in LEVEL]
        require(all(v == (v & MASK) * REPEAT for v in d[:WIDTH] + outputs),
                "accounting bits feed back into the protocol")
        for i, flag in enumerate(outputs[:2]):
            incrementing = COLS[i] & flag
            for j in range(3):
                same = COLS[4 + 3*i + j]
                updated = same ^ ((same ^ INC[i][j]) & incrementing)
                expected = updated & ~COLS[2+i]
                require(d[WIDTH + 3*i + j] == expected, "incorrect restart or transaction count")
        return d[:WIDTH], outputs
