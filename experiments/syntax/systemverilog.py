"""Render a checked XDL design without changing its timing or expression types."""

from . import sv_channels, sv_memory
from .ir import Expr, width
from .names import sv_id


SIZED = frozenset(("slice", "bit_at", "+%", "-%", "+&"))


def fragments(node: Expr, aliases=None):
    """Alternate text and child nodes without assembling intermediate strings."""
    if aliases is not None and node in aliases:
        return (aliases[node],)
    op, args = node.op, node.args
    if op == "ref":
        return (sv_id(node.value.replace(".", "$")),)
    if op == "const":
        return (f"{node.width}'d{node.value}",)
    if op == "!":
        return "(!", args[0], ")"
    if op == "mux":
        return "(", args[0], " ? ", args[1], " : ", args[2], ")"
    if op == "cat":
        return "{", args[0], ", ", args[1], "}"
    if op in SIZED:
        # SystemVerilog uses a size cast. Verilog-2001 assigns this expression
        # to a wire with the exact result width before another node uses it.
        start = f"{node.width}'(" if aliases is None else "("
        if op in ("slice", "bit_at"):
            return start, args[0], f" >> {node.value})"
        return start, args[0], f" {op[0]} ", args[1], ")"
    if op in ("&", "|", "^", "==", "!=", "<", "<=", ">", ">="):
        return "(", args[0], f" {op} ", args[1], ")"
    node.at.error("E_TARGET", f"unsupported operation {op}")


def expression(root: Expr, aliases=None) -> str:
    # Left-associative chains can be deeper than Python's call stack.
    if not root.args:
        return fragments(root, aliases)[0]
    pending, parts = [root], []
    while pending:
        item = pending.pop()
        if isinstance(item, Expr):
            pending.extend(reversed(fragments(item, aliases)))
        else:
            parts.append(item)
    return "".join(parts)


def decl(name, bits):
    name = sv_id(name)
    return name if bits == 1 else f"[{bits-1}:0] {name}"


def verilog_wires(design, lines):
    # Declare user wires before referring to them from a temporary. Each
    # temporary can depend only on earlier temporaries in this traversal.
    for name, wire in design.wires.items():
        lines.append(f"    wire {decl(name, wire.width)};")
    aliases = {}

    def render(node):
        return expression(node, aliases)

    for node in design.nodes():
        if node.op in SIZED:
            name = f"xdl$width${len(aliases)}"
            lines.append(f"    wire {decl(name, node.width)} = {render(node)};")
            aliases[node] = name
    for name, wire in design.wires.items():
        lines.append(f"    assign {sv_id(name)} = {render(wire)};")
    return render


def clock_trigger(domain, simulation):
    clk = sv_id(domain.clock)
    if domain.edge == "both":
        if not simulation:
            domain.at.error("E_TARGET", "dual-edge state requires a target mapping or --sim-rtl")
        return f"posedge {clk} or negedge {clk}"
    edge = "posedge" if domain.edge == "rising" else "negedge"
    return f"{edge} {clk}"


def release_chain(domain, key, trigger):
    """One asynchronous assertion and two release stages per destination."""
    raw = sv_id(domain.reset)
    edge = "posedge" if domain.active_high else "negedge"
    active = raw if domain.active_high else f"!{raw}"
    stages = f"xdl${key}$release"
    local = f"xdl${key}$reset"
    return local, [
        f'    (* ASYNC_REG = "TRUE" *) reg [1:0] {stages};',
        f"    always @({trigger} or {edge} {raw}) begin",
        f"        if ({active}) {stages} <= 2'b11;",
        f"        else {stages} <= {{{stages}[0], 1'b0}};",
        "    end",
        f"    wire {local} = {stages}[1];",
    ]


def emit(design, *, simulation=False, symbol=None, target="sv"):
    if target not in ("sv", "v"):
        design.at.error("E_TARGET", f"unknown RTL target {target}")
    ports = [f"input wire {decl(n, width(w))}" for n, w in design.inputs.items()]
    storage = "reg" if design.latch else "wire"
    ports += [f"output {storage} {decl(n, width(w))}" for n, w in design.outputs.items()]
    lines = [f"module {sv_id(symbol or design.name)}(", "    " + ",\n    ".join(ports), ");"]
    async_regs = design.async_regs
    for n, kind in design.registers.items():
        attr = '(* ASYNC_REG = "TRUE" *) ' if n in async_regs else ""
        lines.append(f"    {attr}reg {decl(n, width(kind))};")
    for name, ch in design.channels.items():
        for field, kind, _ in ch.outputs():
            lines.append(f"    wire {decl(name + '$' + field, width(kind))};")
    for name, ram in design.memories.items():
        lines.extend(sv_memory.declare(name, ram))
    for name, inst in design.instances.items():
        for port in inst.signature.outputs:
            lines.append(f"    wire {decl(name + '$' + port.name, width(port.kind))};")
    if target == "v":
        render = verilog_wires(design, lines)
    else:
        render = expression
        for n, wire in design.wires.items():
            lines.append(f"    wire {decl(n, width(wire.kind))} = {render(wire)};")
    for name, inst in design.instances.items():
        pins = {pin: sv_id(actual) for pin, actual in inst.controls.items()}
        pins.update((pin, render(arg)) for pin, arg in inst.inputs.items())
        pins.update((port.name, f"{name}${port.name}") for port in inst.signature.outputs)
        bindings = ", ".join(f".{sv_id(n)}({value})" for n, value in pins.items())
        lines.append(f"    {sv_id(inst.signature.symbol)} {sv_id(name)}({bindings});")
    if design.latch:
        cond = ("" if design.latch.high else "!") + sv_id(design.latch.gate)
        process = "always @*" if target == "v" else "always_latch"
        lines += [f"    {process} begin", f"        if ({cond}) begin"]
        for n, value in design.drives.items():
            lines.append(f"            {sv_id(n)} <= {render(value)};")
        lines += ["        end", "    end"]
    else:
        for n, value in design.drives.items():
            lines.append(f"    assign {sv_id(n)} = {render(value)};")
    timing = {}
    endpoints = {key for ch in design.channels.values() for key in (ch.source, ch.destination)}
    for key, domain in design.domains.items():
        trigger = edge = clock_trigger(domain, simulation)
        cond = None
        names = [n for n in design.registers if design.owners[n] == key]
        memories = [(n, r) for n, r in design.memories.items() if r.domain == key]
        if not names and not memories and key not in endpoints:
            continue
        if domain.async_sync:
            cond, release = release_chain(domain, key, trigger)
            lines.extend(release)
            trigger += f" or posedge {cond}"
        elif domain.reset:
            cond = ("" if domain.active_high else "!") + sv_id(domain.reset)
        if key in endpoints:
            timing[key] = sv_channels.Timing(edge, trigger, cond)
        for name, ram in memories:
            lines.extend(sv_memory.emit(name, ram, edge, trigger, cond, render, target=target))
        if not names:
            continue
        lines.append(f"    always @({trigger}) begin")
        if domain.reset:
            lines.append(f"        if ({cond}) begin")
            for n in names:
                lines.append(f"            {sv_id(n)} <= {render(design.initial[n])};")
            lines.append("        end else begin")
        indent = "            " if domain.reset else "        "
        for n in names:
            lines.append(f"{indent}{sv_id(n)} <= {render(design.updates[n])};")
        if domain.reset:
            lines.append("        end")
        lines.append("    end")
    for name, ch in design.channels.items():
        lines.extend(sv_channels.emit(name, ch, timing, render))
    return "\n".join([*lines, "endmodule", ""])
