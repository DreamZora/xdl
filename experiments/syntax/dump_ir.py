"""Deterministic, flat JSON for inspecting a single elaborated module."""

import json

from .design import Design, Signature
from .ir import label, width


def location(at):
    return {"line": at.line, "column": at.column, "end_column": at.column + len(at.text)}


def dump(design: Design, source) -> str:
    return json.dumps(module_ir(design, source), indent=2, ensure_ascii=False) + "\n"


def module_ir(design: Design, source):
    ids = {node: i for i, node in enumerate(design.nodes())}
    nodes = []
    for node, index in ids.items():
        entry = {
            "id": index, "op": node.op, "type": label(node.kind), "width": node.width,
            "args": [ids[a] for a in node.args], "at": location(node.at),
        }
        if node.op == "ref":
            entry["signal"] = node.value
        elif node.op == "const":
            entry["value"] = node.value
        elif node.op in ("slice", "bit_at"):
            entry["low"] = node.value
        nodes.append(entry)

    signals = {}
    wires = {n: expr.kind for n, expr in design.wires.items()}
    for role, kinds in (("input", design.inputs), ("output", design.outputs),
                        ("wire", wires), ("register", design.registers)):
        for name, kind in kinds.items():
            signals[name] = {
                "role": role, "type": label(kind), "width": width(kind),
                "domain": design.owners.get(name), "at": location(design.locations[name]),
            }
    for field, roots in (("bind", design.wires), ("reset_value", design.initial),
                         ("next", design.updates), ("follow" if design.latch else "drive", design.drives)):
        for name, expr in roots.items():
            signals[name][field] = ids[expr]

    data = {
        "format": "xumi-ir-v1", "source": str(source), "module": design.name,
        "at": location(design.at), "variant": design.variant, "parameters": design.params,
        **timing(design.signature()),
        "sync_level": {
            name: {"source": sync.source, "stages": [sync.meta, name], "at": location(sync.at)}
            for name, sync in design.synchronizers.items()
        },
        "signals": signals, "nodes": nodes,
    }
    if design.memories:
        data["memories"] = {}
        for name, ram in design.memories.items():
            r, w = ram.read, ram.write
            signals[r.name] = {
                "role": "read_port", "type": label(ram.width), "width": ram.width,
                "domain": ram.domain, "at": location(design.locations[r.name]),
            }
            data["memories"][name] = {
                "width": ram.width, "depth": ram.depth, "at": location(ram.at),
                "domain": ram.domain, "address_width": ram.address_width,
                "read": {"mode": r.mode, "latency": int(r.mode != "read_now"),
                         "address": ids[r.address], "enable": ids.get(r.enable),
                         "result": r.name, "at": location(r.at)},
                "write": {"address": ids[w.address], "data": ids[w.data],
                          "enable": ids[w.enable], "mask": ids.get(w.mask), "at": location(w.at)},
            }
    if design.channels:
        data["channels"] = {}
        for name, ch in design.channels.items():
            for field, kind, domain in ch.outputs():
                signals[f"{name}.{field}"] = {
                    "role": "channel_output", "type": label(kind), "width": width(kind),
                    "domain": domain, "at": location(ch.at),
                }
            data["channels"][name] = {
                "mode": ch.mode, "at": location(ch.at), "source": ch.source,
                "destination": ch.destination, "offer": ids[ch.offer], "accept": ids[ch.accept],
                "stages": 2, "reset": "flush_both", "depth": ch.depth,
            }
            if ch.payload is not None:
                data["channels"][name].update(
                    payload=ids[ch.payload], width=ch.width, gray_pointer_width=ch.depth.bit_length()
                )
    if design.instances:
        data["instances"] = {}
        for name, inst in design.instances.items():
            outputs = {}
            for port in inst.signature.outputs:
                key = f"{name}.{port.name}"
                outputs[port.name] = key
                signals[key] = {
                    "role": "instance_output", "type": label(port.kind), "width": width(port.kind),
                    "domain": design.owners.get(key), "at": location(inst.at),
                }
            data["instances"][name] = {
                "definition": inst.signature.symbol, "at": location(inst.at),
                "domain": design.owners.get(name), "controls": inst.controls,
                "inputs": {pin: ids[expr] for pin, expr in inst.inputs.items()},
                "outputs": outputs,
            }
    if design.constraints:
        data["constraints"] = predicates(design.constraints)
    return data


def predicates(constraints):
    return [{"text": c.text, "at": location(c.at)} for c in constraints]


def timing(signature: Signature):
    domains = {}
    for name, domain in signature.domains:
        reset = None
        if domain.reset:
            reset = {
                "signal": domain.reset, "active_high": domain.active_high,
                "mode": "async_sync" if domain.async_sync else "sync",
                "release_stages": 2 if domain.async_sync else 0,
            }
        domains[name] = {
            "clock": domain.clock, "edge": domain.edge, "reset": reset, "at": location(domain.at),
        }
    latch = signature.latch
    return {
        "domains": domains,
        "latch": {"gate": latch.gate, "high": latch.high, "at": location(latch.at)} if latch else None,
    }


def dump_signature(signature: Signature, source):
    def ports(items):
        return {p.name: {"type": label(p.kind), "width": width(p.kind),
                        "domain": p.domain, "at": location(p.at)} for p in items}

    data = {
        "format": "xumi-signature-v1", "source": str(source), "module": signature.name,
        "parameters": dict(signature.params), "constraints": predicates(signature.constraints),
        "inputs": ports(signature.inputs), "outputs": ports(signature.outputs),
        **timing(signature),
    }
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"
