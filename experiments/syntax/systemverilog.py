"""Render a checked XDL design without changing its timing or expression types."""

from . import sv_channels, sv_memory
from .ir import Expr, width
from .names import sv_id


def fragments(node: Expr):
    """Alternate text and child nodes without assembling intermediate strings."""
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
    if op in ("slice", "bit_at"):
        return f"{node.width}'(", args[0], f" >> {node.value})"
    if op in ("+%", "-%", "+&"):
        # A size cast isolates the operation from its surrounding context.
        return f"{node.width}'(", args[0], f" {op[0]} ", args[1], ")"
    if op in ("&", "|", "^", "==", "!=", "<", "<=", ">", ">="):
        return "(", args[0], f" {op} ", args[1], ")"
    node.at.error("E_TARGET", f"unsupported operation {op}")


def expression(root: Expr) -> str:
    # Left-associative chains can be deeper than Python's call stack.
    if not root.args:
        return fragments(root)[0]
    pending, parts = [root], []
    while pending:
        item = pending.pop()
        if isinstance(item, Expr):
            pending.extend(reversed(fragments(item)))
        else:
            parts.append(item)
    return "".join(parts)


def decl(name, bits):
    name = sv_id(name)
    return name if bits == 1 else f"[{bits-1}:0] {name}"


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


def emit(design, *, simulation=False, symbol=None):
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
    for n, wire in design.wires.items():
        lines.append(f"    wire {decl(n, width(wire.kind))} = {expression(wire)};")
    for name, inst in design.instances.items():
        pins = {pin: sv_id(actual) for pin, actual in inst.controls.items()}
        pins.update((pin, expression(arg)) for pin, arg in inst.inputs.items())
        pins.update((port.name, f"{name}${port.name}") for port in inst.signature.outputs)
        bindings = ", ".join(f".{sv_id(n)}({value})" for n, value in pins.items())
        lines.append(f"    {sv_id(inst.signature.symbol)} {sv_id(name)}({bindings});")
    if design.latch:
        cond = ("" if design.latch.high else "!") + sv_id(design.latch.gate)
        lines += ["    always_latch begin", f"        if ({cond}) begin"]
        for n, value in design.drives.items():
            lines.append(f"            {sv_id(n)} <= {expression(value)};")
        lines += ["        end", "    end"]
    else:
        for n, value in design.drives.items():
            lines.append(f"    assign {sv_id(n)} = {expression(value)};")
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
            lines.extend(sv_memory.emit(name, ram, edge, trigger, cond, expression))
        if not names:
            continue
        lines.append(f"    always @({trigger}) begin")
        if domain.reset:
            lines.append(f"        if ({cond}) begin")
            for n in names:
                lines.append(f"            {sv_id(n)} <= {expression(design.initial[n])};")
            lines.append("        end else begin")
        indent = "            " if domain.reset else "        "
        for n in names:
            lines.append(f"{indent}{sv_id(n)} <= {expression(design.updates[n])};")
        if domain.reset:
            lines.append("        end")
        lines.append("    end")
    for name, ch in design.channels.items():
        lines.extend(sv_channels.emit(name, ch, timing, expression))
    return "\n".join([*lines, "endmodule", ""])
