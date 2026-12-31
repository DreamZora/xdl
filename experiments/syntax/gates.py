"""Bit-blast a checked Xumi design directly into a structural, generic gate netlist.

Only the serialization uses RTLIL syntax. No RTL front end, word-level cells or
external tool participates in construction. Bit tuples are least-significant first.
"""

from typing import NamedTuple

from . import gates_channel
from .ir import width


ZERO, ONE = "1'0", "1'1"


def constant(value, bits):
    return tuple(ONE if value >> i & 1 else ZERO for i in range(bits))


def ident(name):
    return "\\" + name.replace(".", "$")


def bundle(bits):
    if len(bits) == 1:
        return bits[0]
    return "{ " + " ".join(reversed(bits)) + " }"


class Clock(NamedTuple):
    clock: str
    edge: str
    reset: str | None = None
    active_high: bool = True
    asynchronous: bool = False


class Netlist:
    def __init__(self, at):
        self.at = at
        self.signals = {}
        self.wires = []
        self.body = []
        self.gates = {}
        self.cells = 0

    def location(self):
        return f'  attribute \\xumi_at "{self.at.line}:{self.at.column}"'

    def wire(self, name, bits, *, sync=False, port=""):
        wire = ident(name)
        self.wires.append(self.location())
        if sync:
            self.wires.append('  attribute \\ASYNC_REG "TRUE"')
        self.wires.append(f"  wire width {bits}{port} {wire}")
        signal = (wire,) if bits == 1 else tuple(f"{wire} [{i}]" for i in range(bits))
        self.signals[name] = signal
        return signal

    def signal(self, name):
        return self.signals[name]

    def connect(self, name, bits):
        self.body.append(f"  connect {ident(name)} {bundle(bits)}")

    def cell(self, kind, pins, name=None):
        self.cells += 1
        instance = ident(name) if name else f"$c{self.cells}"
        self.body.extend((self.location(), f"  cell {kind} {instance}"))
        self.body.extend(f"    connect \\{pin} {value}" for pin, value in pins.items())
        self.body.append("  end")

    def logic(self, op, **pins):
        # Only combinational gates may share outputs.
        key = (op, *pins.values())
        if key not in self.gates:
            y = f"$w{len(self.gates)}"
            self.wires.append(f"  wire {y}")
            self.cell(f"$_{op}_", dict(pins, Y=y))
            self.gates[key] = y
        return self.gates[key]

    def not_(self, a):
        if a in (ZERO, ONE):
            return ZERO if a == ONE else ONE
        return self.logic("NOT", A=a)

    def and_(self, a, b):
        if ZERO in (a, b):
            return ZERO
        if ONE in (a, b):
            return b if a == ONE else a
        return self.logic("AND", A=a, B=b)

    def or_(self, a, b):
        if ONE in (a, b):
            return ONE
        if ZERO in (a, b):
            return b if a == ZERO else a
        return self.logic("OR", A=a, B=b)

    def xor(self, a, b):
        if ZERO in (a, b):
            return b if a == ZERO else a
        if ONE in (a, b):
            return self.not_(b if a == ONE else a)
        return self.logic("XOR", A=a, B=b)

    def mux(self, sel, low, high):
        if low == high or sel == ZERO:
            return low
        if sel == ONE:
            return high
        if (low, high) == (ZERO, ONE):
            return sel
        if (low, high) == (ONE, ZERO):
            return self.not_(sel)
        return self.logic("MUX", A=low, B=high, S=sel)

    def choose(self, sel, low, high):
        return tuple(self.mux(sel, a, b) for a, b in zip(low, high, strict=True))

    def add(self, a, b, *, extend=False, subtract=False):
        # Two's complement subtraction inverts b and seeds carry-in with 1.
        result = []
        carry = ONE if subtract else ZERO
        for x, y in zip(a, b, strict=True):
            propagate = self.xor(x, self.not_(y) if subtract else y)
            result.append(self.xor(propagate, carry))
            if len(result) != len(a) or extend:
                carry = self.mux(propagate, x, carry)
        if extend:
            result.append(carry)
        return tuple(result)

    def equal(self, a, b):
        different = [self.xor(x, y) for x, y in zip(a, b, strict=True)]
        while len(different) > 1:
            if len(different) % 2:
                different.append(ZERO)
            different = [self.or_(x, y) for x, y in zip(different[::2], different[1::2])]
        return self.not_(different[0])

    def less(self, a, b):
        # Each more significant mismatch overrides the decision on lower bits.
        result = ZERO
        for x, y in zip(a, b, strict=True):
            result = self.mux(self.xor(x, y), result, y)
        return result

    def expression(self, node, values):
        op = node.op
        if op == "ref":
            return self.signal(node.value)
        if op == "const":
            return constant(node.value, node.width)
        args = [values[arg] for arg in node.args]
        a = args[0]
        if op in ("slice", "bit_at"):
            return a[node.value:node.value + node.width]
        if op == "!":
            return (self.not_(a[0]),)
        b = args[1]
        if op == "mux":
            return self.choose(a[0], args[2], b)
        if op == "cat":
            return b + a
        if op in ("+%", "-%", "+&"):
            return self.add(a, b, extend=op == "+&", subtract=op == "-%")
        if op in ("&", "|", "^"):
            gate = {"&": self.and_, "|": self.or_, "^": self.xor}[op]
            return tuple(gate(x, y) for x, y in zip(a, b, strict=True))
        if op in ("==", "!="):
            eq = self.equal(a, b)
            return (eq if op == "==" else self.not_(eq),)
        if op in ("<", ">", "<=", ">="):
            lt = self.less(a, b) if op in ("<", ">=") else self.less(b, a)
            return (lt if op in ("<", ">") else self.not_(lt),)
        node.at.error("E_TARGET", f"unsupported gate operation {op}")

    def dff(self, clock, d, q, init=0):
        for i, (data, out) in enumerate(zip(d, q, strict=True)):
            pins = dict(D=data, C=clock.clock, Q=out)
            if clock.reset is None or init is None:
                kind = f"$_DFF_{clock.edge}_"
            else:
                pins["R"] = clock.reset
                sync = "" if clock.asynchronous else "S"
                polarity = "P" if clock.active_high else "N"
                kind = f"$_{sync}DFF_{clock.edge}{polarity}{init >> i & 1}_"
            self.cell(kind, pins)

    def timing(self, key, domain):
        self.at = domain.at
        if domain.edge == "both":
            self.at.error("E_TARGET", "dual-edge state has no generic gate mapping")
        clock = Clock(ident(domain.clock), "P" if domain.edge == "rising" else "N",
                      ident(domain.reset) if domain.reset else None,
                      domain.active_high, domain.async_sync)
        if domain.async_sync:
            stages = self.wire(f"xumi${key}$release", 2, sync=True)
            self.dff(clock, (ZERO, stages[0]), stages, init=3)
            clock = clock._replace(reset=stages[1], active_high=True)
        return clock

    def memory(self, name, clock, wa, data, enables, ra, depth=None):
        capacity = 1 << len(wa)
        depth = depth if depth is not None else capacity
        words = []
        for address in range(depth):
            word = self.wire(f"{name}${address}", len(data))
            words.append(word)
            match = self.equal(wa, constant(address, len(wa)))
            for d, q, en in zip(data, word, enables, strict=True):
                self.cell(f"$_DFFE_{clock.edge}P_",
                          dict(C=clock.clock, D=d, Q=q, E=self.and_(match, en)))
        # Pad only the read mux leaves. There are exactly depth writable words.
        words.extend([(ZERO,) * len(data)] * (capacity - depth))
        for select in ra:
            words = [self.choose(select, a, b) for a, b in zip(words[::2], words[1::2])]
        return words[0]

    def ram(self, name, ram, clock, expr):
        self.at = ram.at
        r, w = ram.read, ram.write
        wa, ra, data = expr[w.address], expr[r.address], expr[w.data]
        enabled = expr[w.enable][0]
        if clock.reset:
            inactive = self.not_(clock.reset) if clock.active_high else clock.reset
            enabled = self.and_(enabled, inactive)
        if ram.depth < 1 << len(wa):
            enabled = self.and_(enabled, self.less(wa, constant(ram.depth, len(wa))))
        mask = expr[w.mask] if w.mask else (ONE,) * ram.width
        enables = tuple(self.and_(enabled, bit) for bit in mask)
        old = self.memory(name, clock, wa, data, enables, ra, ram.depth)
        if r.mode == "read_now":
            self.connect(r.name, old)
            return
        if r.mode == "read_new":
            match = self.equal(wa, ra)
            old = tuple(self.mux(self.and_(match, enable), previous, new)
                        for enable, previous, new in zip(enables, old, data, strict=True))
        result = self.signal(r.name)
        self.dff(clock, self.choose(expr[r.enable][0], result, old), result)

    def declare(self, design):
        order = 0
        for direction, ports in (("input", design.inputs), ("output", design.outputs)):
            for name, kind in ports.items():
                order += 1
                self.at = design.locations[name]
                self.wire(name, width(kind), port=f" {direction} {order}")
        syncs = design.async_regs
        for name, kind in design.registers.items():
            self.at = design.locations[name]
            self.wire(name, width(kind), sync=name in syncs)
        for name, expr in design.wires.items():
            self.at = design.locations[name]
            self.wire(name, expr.width)
        for name, inst in design.instances.items():
            self.at = inst.at
            for port in inst.signature.outputs:
                self.wire(f"{name}.{port.name}", width(port.kind))
        for ram in design.memories.values():
            self.at = ram.read.at
            self.wire(ram.read.name, ram.width)
        for name, ch in design.channels.items():
            self.at = ch.at
            for field, kind, _ in ch.outputs():
                self.wire(f"{name}.{field}", width(kind))

    def build(self, design):
        self.declare(design)
        timing = {key: self.timing(key, domain) for key, domain in design.domains.items()}
        expr = {}
        for node in design.nodes():
            self.at = node.at
            expr[node] = self.expression(node, expr)
        for name, wire in design.wires.items():
            self.connect(name, expr[wire])
        for name, inst in design.instances.items():
            self.at = inst.at
            pins = {pin: ident(value) for pin, value in inst.controls.items()}
            pins.update((pin, bundle(expr[value])) for pin, value in inst.inputs.items())
            pins.update((port.name, ident(f"{name}.{port.name}")) for port in inst.signature.outputs)
            self.cell(ident(inst.signature.symbol), pins, name)
        for name, value in design.updates.items():
            self.at = value.at
            init = design.initial.get(name)
            self.dff(timing[design.owners[name]], expr[value], self.signal(name),
                     init=init.value if init else None)
        for name, ram in design.memories.items():
            self.ram(name, ram, timing[ram.domain], expr)
        for name, ch in design.channels.items():
            self.at = ch.at
            gates_channel.emit(self, name, ch, timing, expr)
        for name, drive in design.drives.items():
            if design.latch:
                latch = design.latch
                self.at = latch.at
                kind = "$_DLATCH_P_" if latch.high else "$_DLATCH_N_"
                for d, q in zip(expr[drive], self.signal(name), strict=True):
                    self.cell(kind, dict(E=ident(latch.gate), D=d, Q=q))
            else:
                self.connect(name, expr[drive])


def emit(design, *, symbol=None):
    net = Netlist(design.at)
    net.build(design)
    return "\n".join([f"module {ident(symbol or design.name)}", *net.wires, *net.body, "end", ""])
