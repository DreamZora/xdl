"""Estimate the guard from exported IR, separately from the simulator."""
from collections import Counter
from functools import cache
import json

from ..n4b.scale.native import run


def inventory(ir):
    defs = ir["definitions"]
    literals = {}
    export_literals = {}

    @cache
    def shape(name):
        unit = defs[name]
        cells = unit.get("instances", {})
        mems = unit.get("memories", {})
        # IR v1 describes both synchronizer flops. The expansion guard is
        # applied to the original sync_level signal before these extra
        # root nodes and the first-stage name are appended by the exporter.
        signals, nodes = unit["signals"].copy(), unit["nodes"]
        bits = sum(s["width"] for s in signals.values() if s["role"] == "register")
        export_literals[name] = sum(x["op"] == "const" for x in nodes)
        extra = set()
        levels = unit["sync_level"]
        for sync, level in levels.items():
            meta, final = level["stages"]
            if sync != final or not meta.startswith("xumi$"):
                raise ValueError(f"unexpected synchronizer {name}.{sync}")
            for pin, source in [(meta, level["source"]), (final, meta)]:
                obj = signals[pin]
                nxt = nodes[obj["next"]]
                if nxt["op"] != "ref" or nxt["signal"] != source:
                    raise ValueError(f"unexpected synchronizer source {name}.{pin}")
                extra.add(obj["next"])
                if "reset_value" in obj:
                    reset = nodes[obj["reset_value"]]
                    if reset["op"] != "const" or reset["value"] != 0:
                        raise ValueError(f"unexpected synchronizer reset {name}.{pin}")
                    extra.add(obj["reset_value"])
            del signals[meta]
        if extra != set(range(len(nodes)-len(extra), len(nodes))):
            raise ValueError(f"unexpected extra root positions {name}")
        nodes = nodes[:len(nodes)-len(extra)]
        literals[name] = sum(x["op"] == "const" for x in nodes)
        count = Counter(instances=1, signals=len(signals), nodes=len(nodes), memories=len(mems),
                        registers=bits, exported_extra=len(extra)+len(levels),
                        memory_bits=sum(m["depth"] * m["width"] for m in mems.values()),
                        names=sum(len(k.encode()) for k in signals)
                        + sum(len(v["signal"].encode()) for v in nodes if v["op"] == "ref")
                        + sum(len(k.encode())+len(m["read"]["result"].encode()) for k, m in mems.items()))
        copies = Counter({name: 1})
        depth = 0
        for alias, call in cells.items():
            sub, children, levels = shape(call["definition"])
            count.update(sub)
            copies.update(children)
            count["names"] += (len(alias.encode()) + 1) * sub["records"]
            depth = max(depth, levels + 1)
        count["records"] = sum(count[k] for k in ("nodes", "signals", "instances", "memories"))
        return count, copies, depth

    counts, copies, depth = shape(ir["top"])
    shared = sum((n - 1) * literals[name] for name, n in copies.items())
    export_shared = sum((n - 1) * export_literals[name] for name, n in copies.items())
    return dict(children=counts["instances"] - 1, specializations=len(copies), depth=depth,
                naive_export_charge=counts["records"]+counts["exported_extra"]-export_shared,
                definitions=len({defs[name]["module"] for name in copies}),
                register_bits=counts["registers"], memory_bits=counts["memory_bits"],
                memories=counts["memories"], nodes=counts["nodes"], signals=counts["signals"],
                names=counts["names"], records=counts["records"], charged=counts["records"] - shared)


def command(msg):
    return [msg["top"], *(a for name in msg["libs"] for a in ("--lib", name)),
            *(a for k, p in msg.get("images", {}).items() for a in ("--image", f"{k}={p}"))]


def measure(work, compiler, msg):
    raw, cost = run(work, [compiler, *command(msg), "--emit", "ir"])
    return dict(ir=cost, shape=inventory(json.loads(raw)))
