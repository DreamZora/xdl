"""Check the elaborated graph independently of source syntax and output format."""

from .design import Design
from .instances import controls as instance_controls
from .ir import Expr, nodes


def well_typed(node: Expr) -> bool:
    op, kind, value = node.op, node.kind, node.value
    if kind != "bit" and (type(kind) is not int or kind < 1):
        return False
    if op == "ref":
        return not node.args and isinstance(value, str)
    if op == "const":
        return not node.args and type(value) is int and value >= 0 and value.bit_length() <= node.width
    if op in ("slice", "bit_at"):
        return (len(node.args) == 1 and (kind == "bit") == (op == "bit_at")
                and type(value) is int and 0 <= value <= node.args[0].width - node.width)
    if value is not None:
        return False
    if op == "!":
        return kind == "bit" and len(node.args) == 1 and node.args[0].kind == "bit"
    if op == "mux":
        return tuple(a.kind for a in node.args) == ("bit", kind, kind)
    if len(node.args) != 2:
        return False
    a, b = node.args
    if op == "cat":
        return kind == a.width + b.width
    if a.kind != b.kind:
        return False
    if op in ("+%", "-%", "+&"):
        return a.kind != "bit" and kind == a.width + int(op == "+&")
    if op in ("&", "|", "^"):
        return kind == a.kind
    return op in ("==", "!=", "<", "<=", ">", ">=") and kind == "bit"


def verify(d: Design):
    """Recheck root types, reference bindings, state and legal domain crossings."""
    if d.updates.keys() != d.registers.keys() or d.drives.keys() != d.outputs.keys():
        d.at.error("E_IR", "incomplete or unexpected register/output definitions")
    if d.latch and (d.domains or d.inputs.get(d.latch.gate) not in ("bit", "clock")):
        d.latch.at.error("E_IR", "invalid latch control")
    if d.registers and not d.domains:
        d.at.error("E_IR", "registers without a domain")
    for domain in d.domains.values():
        if domain.edge not in ("rising", "falling", "both") or d.inputs.get(domain.clock) != "clock":
            domain.at.error("E_IR", "invalid clock or trigger")
        if domain.reset and d.inputs.get(domain.reset) not in ("bit", "reset"):
            domain.at.error("E_IR", "invalid reset")
        if domain.async_sync and (not domain.reset or domain.edge == "both"):
            domain.at.error("E_IR", "invalid reset release")
    controls = {domain.reset for domain in d.domains.values()}
    readable = {n: kind for n, kind in d.inputs.items()
                if kind not in ("clock", "reset") and n not in controls}
    readable.update(d.registers)
    crossings = {}
    async_regs = d.async_regs
    for dest, sync in d.synchronizers.items():
        # No other path may observe the first stage or read a foreign value.
        domain = d.domains.get(d.owners.get(dest))
        if not domain or domain.edge == "both":
            sync.at.error("E_IR", f"invalid sync_level destination for {dest}")
        for name, source in ((dest, sync.meta), (sync.meta, sync.source)):
            update = d.updates.get(name)
            if (not update or update.op != "ref" or update.value != source or
                    d.registers[name] != "bit" or d.owners.get(name) != d.owners.get(dest)):
                sync.at.error("E_IR", f"broken sync_level chain for {dest}")
        if d.owners.get(sync.source) == d.owners.get(dest) or not (
            d.owners.get(sync.source) == "async" or
            (sync.source in d.registers and sync.source not in async_regs)
        ):
            sync.at.error("E_IR", f"invalid sync_level source for {dest}")
        crossings[sync.meta] = sync.source

    def check(name, expr, kind):
        if expr.kind != kind:
            expr.at.error("E_IR", f"incorrect type for {name}")
        owner = d.owners.get(name)
        if d.domains and owner not in d.domains:
            expr.at.error("E_IR", f"missing domain for {name}")
        for node in (nodes((expr,)) if expr.args else (expr,)):
            if not well_typed(node):
                node.at.error("E_IR", f"invalid {node.op} node in {name}")
            if node.op != "ref":
                continue
            source = node.value
            if readable.get(source) != node.kind:
                node.at.error("E_IR", f"unbound or mistyped reference {source} in {name}")
            if source in crossings and name not in d.synchronizers:
                node.at.error("E_IR", f"internal stage {source} escapes its synchronizer")
            if d.owners.get(source) != owner and crossings.get(name) != source:
                node.at.error("E_IR", f"unchecked crossing from {source} to {name}")

    taken = set(d.inputs) | set(d.outputs) | set(d.wires) | set(d.registers) | set(d.instances)
    for name, ch in d.channels.items():
        ch.check(d.domains, "E_IR")
        if (name not in d.locations or name in taken or
                ch.offer is None or ch.accept is None or
                (ch.payload is None) != (ch.width is None)):
            ch.at.error("E_IR", f"invalid endpoints for {name}")
        taken.add(name)
        for field, kind, domain in ch.outputs():
            key = f"{name}.{field}"
            if d.owners.get(key) != domain or key in taken:
                ch.at.error("E_IR", f"invalid channel output {key}")
            readable[key] = kind
    ports = {}
    for name, ram in d.memories.items():
        domain = d.domains.get(ram.domain)
        if (not domain or domain.edge == "both" or d.owners.get(name) != ram.domain or
                name not in d.locations or name in taken or
                type(ram.depth) is not int or type(ram.width) is not int or
                not ram.read or not ram.write or ram.depth < 1 or ram.width < 1):
            ram.at.error("E_IR", f"invalid RAM {name}")
        r = ram.read
        if (r.name in taken or r.name in d.memories or
                r.mode not in ("read_now", "read_old", "read_new") or
                (r.enable is None) != (r.mode == "read_now") or
                d.owners.get(r.name) != ram.domain or r.name not in d.locations or r.name in ports):
            r.at.error("E_IR", f"invalid read port for {name}")
        ports[r.name] = ram

    # Only earlier lets are visible. Registers are cuts, so feedback through
    # old state is legal while a self-referential combinational wire is not.
    for name in d.locations:
        if name in d.wires:
            expr = d.wires[name]
            check(name, expr, expr.kind)
            readable[name] = expr.kind
        elif name in ports:
            ram = ports[name]
            check(name, ram.read.address, ram.address_width)
            if ram.read.enable:
                check(name, ram.read.enable, "bit")
            readable[name] = ram.width
        elif name in d.instances:
            inst = d.instances[name]
            owner = d.owners.get(name)
            sig = inst.signature
            pins = instance_controls(sig, d.domains.get(owner), inst.at)
            data = {p.name: p.kind for p in sig.inputs if p.name not in pins}
            if pins != inst.controls or data.keys() != inst.inputs.keys():
                inst.at.error("E_IR", f"invalid bindings for {name}")
            for port, arg in inst.inputs.items():
                check(name, arg, data[port])
            for port in sig.outputs:
                full = f"{name}.{port.name}"
                if d.owners.get(full) != owner:
                    inst.at.error("E_IR", f"invalid domain for {full}")
                readable[full] = port.kind
    for name, ram in d.memories.items():
        w = ram.write
        check(name, w.address, ram.address_width)
        check(name, w.data, ram.width)
        check(name, w.enable, "bit")
        if w.mask:
            check(name, w.mask, ram.width)

    for name, ch in d.channels.items():
        check(f"{name}.ready", ch.offer, "bit")
        check(f"{name}.valid", ch.accept, "bit")
        if ch.payload is not None:
            check(f"{name}.ready", ch.payload, ch.width)
    for name, expr in d.updates.items():
        check(name, expr, d.registers[name])
        domain = d.domains[d.owners[name]]
        if bool(domain.reset) != (name in d.initial):
            expr.at.error("E_IR", f"reset coverage differs from domain for {name}")
    for name, expr in d.initial.items():
        if name not in d.registers or expr.op != "const":
            expr.at.error("E_IR", f"invalid reset for {name}")
        check(name, expr, d.registers[name])
    for name, expr in d.drives.items():
        check(name, expr, d.outputs[name])
