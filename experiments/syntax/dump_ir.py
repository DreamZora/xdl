"""Deterministic, flat JSON for inspecting a single elaborated module."""

import json

from .design import Design
from .ir import label, width


def location(at):
    return {"line": at.line, "column": at.column, "end_column": at.column + len(at.text)}


def dump(design: Design, source) -> str:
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

    domains = {}
    for name, domain in design.domains.items():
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
    latch = design.latch
    data = {
        "format": "xdl-ir-v1", "source": str(source), "module": design.name,
        "at": location(design.at), "variant": design.variant, "parameters": design.params,
        "domains": domains,
        "latch": {"gate": latch.gate, "high": latch.high, "at": location(latch.at)} if latch else None,
        "sync_level": {
            name: {"source": sync.source, "stages": [sync.meta, name], "at": location(sync.at)}
            for name, sync in design.synchronizers.items()
        },
        "signals": signals, "nodes": nodes,
    }
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"
