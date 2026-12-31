"""Extract simultaneous next-state and output truth tables from real gate nets."""
from graphlib import TopologicalSorter
from operator import and_, or_, xor
from pathlib import Path
import json

from xumi_tools.coverage import require
from ..syntax.verify_rtl import run

HERE = Path(__file__).resolve().parent
SOURCE = HERE.parents[1]/"examples/stage67/Recovery.xum"
DATA = ("offer", "freeze", "take", "lost", "give_up")
CLOCKS = ("tx_clk", "rx_clk")
RESETS = ("tx_rst", "rx_rst")
LEVELS = ("ready", "safe", "effect", "uncertain", "abandoned")
WIDTHS = dict.fromkeys(DATA + CLOCKS + RESETS + LEVELS, 1) | dict(serial=3, total=3)
TX = ("request", "xumi$confirmed$meta", "confirmed", "issued")
RX = ("answer", "prepared", "committed", "unknown_result", "xumi$visible$meta", "visible", "effects")
# Evaluate the 32 data combinations in parallel. Bit i is the result with
# offer + 2*freeze + 4*take + 8*lost + 16*give_up = i.
MASK = (1 << 32) - 1
COLS = [sum(1 << i for i in range(32) if i >> k & 1) for k in range(5)]
OPS = {"$_NOT_": ("A", lambda a: MASK ^ a), "$_AND_": ("AB", and_),
       "$_OR_": ("AB", or_), "$_XOR_": ("AB", xor),
       "$_MUX_": ("ABS", lambda a, b, s: a ^ ((a ^ b) & s))}


def extract(work, command):
    run(work, *command, "--emit", "v", "-o", "dut.v")
    prove = " ".join(f"-prove {name} 0" for name in TX+RX)
    # SAT advances both clocks. It is used only for the reset implication.
    script = ("read_verilog dut.v; hierarchy -check -top Recovery; proc; flatten; techmap; "
              "opt_clean; check -assert; write_json dut.json; "
              f"sat -seq 2 -set-at 1 tx_rst 1 -set-at 1 rx_rst 1 -prove-skip 1 {prove} -verify")
    log = run(work, "yosys", "-p", script)
    (work/"cold.log").write_text(log)
    require("No constraints for initial state found." in log and
            log.count("Import proof-constraint:") == len(TX+RX)
            and "SAT proof finished - no model found: SUCCESS!" in log, "cold reset not proved")
    return Circuit(json.loads((work/"dut.json").read_text())["modules"]["Recovery"])


class Circuit:
    def __init__(self, module):
        ports = module["ports"]
        require(ports.keys() == WIDTHS.keys(), "unexpected interface")
        for name, width in WIDTHS.items():
            direction = "input" if name in DATA+CLOCKS+RESETS else "output"
            require(ports[name]["direction"] == direction and len(ports[name]["bits"]) == width, name)
        pins = {name: p["bits"][0] for name, p in ports.items()}
        self.levels = [pins[k] for k in LEVELS]
        self.base = {pins[k]: v for k, v in zip(DATA, COLS, strict=True)}
        self.base.update({pins[k]: 0 for k in RESETS})
        self.base.update({"0": 0, "1": MASK})
        q, owners = [], {}
        for clock, names in zip(CLOCKS, (TX, RX), strict=True):
            for name in names:
                bits = module["netnames"][name]["bits"]
                require(len(bits) == (3 if name in ("issued", "effects") else 1), name)
                q.extend(bits)
                owners.update(dict.fromkeys(bits, pins[clock]))
        require(ports["serial"]["bits"] == q[3:6] and ports["total"]["bits"] == q[12:15],
                "aliased counter")
        self.tx = (1 << 6)-1
        self.q = q
        sources = q+[pins[k] for k in DATA+CLOCKS+RESETS]
        require(len(set(sources)) == len(sources) and all(type(n) is int for n in sources), "aliased Q or input")
        parents, funcs, regs = {}, {}, {}
        for cell in module["cells"].values():
            op, wires = cell["type"], cell["connections"]
            require(all(len(a) == 1 for a in wires.values()), "non-scalar gate")
            p = {k: b[0] for k, b in wires.items()}
            if op == "$_DFF_P_":
                require(set(p) == set("CDQ") and p["Q"] not in regs and
                        owners.get(p["Q"]) == p["C"], "wrong clock or register")
                regs[p["Q"]] = p["D"]
            else:
                require(op in OPS, op)
                args, func = OPS[op]
                require(set(p) == set(args+"Y") and type(p["Y"]) is int
                        and p["Y"] not in parents and p["Y"] not in sources, "bad gate")
                parents[p["Y"]] = tuple(p[k] for k in args)
                funcs[p["Y"]] = func
        require(regs.keys() == owners.keys(), "incomplete state")
        self.d = [regs[n] for n in q]
        self.program = []
        resolved = set(self.base) | set(q)
        counters = set(q[3:6]+q[12:])
        depends = set(counters)
        for net in TopologicalSorter(parents).static_order():
            if net in parents:
                self.program.append((net, funcs[net], parents[net]))
                resolved.add(net)
                if depends.intersection(parents[net]):
                    depends.add(net)
            require(net in resolved, "undriven or clock as data")
        require(set(self.levels+self.d) <= resolved, "undriven D or output")
        controls = self.levels + [regs[n] for n in q if n not in counters]
        require(depends.isdisjoint(controls), "counter feedback into control")

    def table(self, state):
        values = self.base.copy()
        for i, pin in enumerate(self.q):
            values[pin] = MASK if state >> i & 1 else 0
        for y, func, args in self.program:
            values[y] = func(*(values[n] for n in args))
        ds = [values[n] for n in self.d]
        for data in range(32):
            levels = tuple(values[n] >> data & 1 for n in self.levels)
            nxt = sum((bits >> data & 1) << i for i, bits in enumerate(ds))
            diff = state ^ nxt
            yield levels, (state, state ^ (diff & self.tx), state ^ (diff & ~self.tx), nxt)


def counts(state):
    return state >> 3 & 7, state >> 12 & 7
