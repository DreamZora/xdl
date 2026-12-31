"""Lower a checked flat Xumi graph into one LLVM function per specialization."""

OPS = {"&": "and", "|": "or", "+%": "add"}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def width(record):
    bits = record["width"]
    require(type(bits) is int and 1 <= bits <= 128, "expected width 1..128")
    return bits


def interface(graph):
    require(graph["format"] == "xumi-ir-v1" and graph["variant"] == "next"
            and graph["latch"] is None and not graph["sync_level"]
            and len(graph["domains"]) <= 1, "expected flat combinational or single-domain IR")
    inputs, registers, outputs = {}, {}, {}
    clocks = []
    for name, sig in graph["signals"].items():
        bits = width(sig)
        match sig["role"]:
            case "input" if sig["type"] == "clock":
                clocks.append(name)
            case "input":
                inputs[name] = bits
            case "register":
                registers[name] = bits
            case "output":
                outputs[name] = bits
            case "wire":
                pass
            case other:
                raise ValueError(f"unsupported role {other}")
    require(outputs, "no outputs")
    reset = None
    if graph["domains"]:
        domain, = graph["domains"].values()
        rst = domain["reset"]
        require(registers and domain["edge"] == "rising" and clocks == [domain["clock"]]
                and rst and rst["mode"] == "sync" and rst["active_high"] is True
                and inputs.get(rst["signal"]) == 1 and rst["priority"] == "before_update"
                and rst["release_stages"] == 0, "expected rising clock with synchronous high reset")
        reset = rst["signal"]
    else:
        require(not registers and not clocks, "unexpected clock or register")
    return inputs, registers, outputs, reset


class Emitter:
    def __init__(self, graph):
        self.graph = graph
        self.lines = ["define void @xumi_step(ptr %base) {"]
        self.values = {}

    def emit(self, expr):
        result = f"%v{len(self.lines)}"
        self.lines.append(f"  {result} = {expr}")
        return result

    def address(self, slot):
        return self.emit(f"getelementptr i128, ptr %base, i64 {slot}")

    def load(self, slot, bits):
        raw = self.emit(f"load i128, ptr {self.address(slot)}, align 8")
        return raw if bits == 128 else self.emit(f"trunc i128 {raw} to i{bits}")

    def store(self, slot, bits, value):
        raw = value if bits == 128 else self.emit(f"zext i{bits} {value} to i128")
        self.lines.append(f"  store i128 {raw}, ptr {self.address(slot)}, align 8")

    def expression(self, node):
        w = width(node)
        op = node["op"]
        args = [self.node(i) for i in node["args"]]
        values = [v for v, _ in args]
        widths = [b for _, b in args]
        if op == "const" and not args:
            n = node["value"]
            require(type(n) is int and 0 <= n < 1 << w, "invalid integer")
            return str(n)
        if op == "ref" and not args:
            name = node["signal"]
            sig = self.graph["signals"][name]
            require(width(sig) == w, "reference width")
            if sig["role"] == "wire":
                return self.node(sig["bind"], w)[0]
            return self.values[name]
        if op == "mux" and widths == [1, w, w]:
            cond, yes, no = values
            return self.emit(f"select i1 {cond}, i{w} {yes}, i{w} {no}")
        if op == "!" and widths == [w]:
            return self.emit(f"xor i{w} {values[0]}, -1")
        if op in OPS and widths == [w, w]:
            return self.emit(f"{OPS[op]} i{w} {values[0]}, {values[1]}")
        if op == "+&" and widths == [w-1, w-1]:
            a, b = (self.emit(f"zext i{w-1} {v} to i{w}") for v in values)
            return self.emit(f"add i{w} {a}, {b}")
        if op in ("slice", "bit_at") and len(args) == 1:
            value, bits = args[0]
            low = node["low"]
            require(type(low) is int and 0 <= low <= bits-w, "invalid slice")
            if low:
                value = self.emit(f"lshr i{bits} {value}, {low}")
            return value if bits == w else self.emit(f"trunc i{bits} {value} to i{w}")
        raise ValueError(f"unsupported node {node['id']} {op} {widths} -> {w}")

    def node(self, index, expected=None):
        require(type(index) is int and 0 <= index < len(self.nodes), "invalid node reference")
        value, w = self.nodes[index]
        require(expected in (None, w), "node width mismatch")
        return value, w

    def settle(self, outputs, offset):
        self.nodes = []
        for i, node in enumerate(self.graph["nodes"]):
            require(node["id"] == i, "non-dense node IDs")
            self.nodes.append((self.expression(node), width(node)))
        for slot, (name, w) in enumerate(outputs.items(), offset):
            value, _ = self.node(self.graph["signals"][name]["drive"], w)
            self.store(slot, w, value)

    def lower(self, inputs, registers, outputs, reset):
        for slot, (name, w) in enumerate((inputs | registers).items()):
            self.values[name] = self.load(slot, w)
        offset = len(inputs) + len(registers)
        # Expressions use immutable SSA values from the old bank. Even a
        # register updated earlier in this loop cannot affect another's RHS.
        self.settle(outputs, offset)
        if registers:
            for slot, (name, w) in enumerate(registers.items(), len(inputs)):
                sig = self.graph["signals"][name]
                init, _ = self.node(sig["reset_value"], w)
                nxt, _ = self.node(sig["next"], w)
                require(self.graph["nodes"][sig["reset_value"]]["op"] == "const",
                        "expected constant reset")
                value = self.emit(f"select i1 {self.values[reset]}, i{w} {init}, i{w} {nxt}")
                self.values[name] = value
                self.store(slot, w, value)
            self.settle(outputs, offset + len(outputs))
        return "\n".join(self.lines + ["  ret void", "}"])
