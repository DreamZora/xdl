"""Find one complete path that explains the logic depth on the replayed MCU."""
from collections import Counter
from functools import cache


def longest(top):
    """Follow data and synchronous control dependencies. Never cross a flop."""
    labels = {}
    for name, net in top["netnames"].items():
        if net.get("hide_name"):
            continue
        for i, bit in enumerate(net["bits"]):
            label = name if len(net["bits"]) == 1 else f"{name}[{i}]"
            if bit not in labels or len(label) < len(labels[bit]):
                labels[bit] = label

    roots, ends, gates = {}, [], {}
    for name, port in top["ports"].items():
        for i, bit in enumerate(port["bits"]):
            label = name if len(port["bits"]) == 1 else f"{name}[{i}]"
            if port["direction"] == "input":
                roots[bit] = label
            else:
                ends.append((bit, label))
    for cell in top["cells"].values():
        kind, pins = cell["type"], cell["connections"]
        if kind == "$scopeinfo":
            continue
        if "DFF" in kind:
            q, = pins["Q"]
            label = labels.get(q, f"bit[{q}]")
            roots[q] = label + ".Q"
            ends.extend((bits[0], label + "." + pin) for pin, bits in pins.items()
                        if pin not in ("C", "Q"))
        else:
            y, = pins["Y"]
            gates[y] = kind, [b[0] for pin, b in pins.items() if pin != "Y"]

    @cache
    def path(bit):
        if bit in roots:
            return 0, roots[bit], ()
        if bit in ("0", "1", "x"):
            return 0, bit, ()
        kind, drivers = gates[bit]
        distance, start, trace = max(path(d) for d in drivers)
        return distance + 1, start, trace + (kind,)

    (_, first, kinds), last = max((path(b), label) for b, label in ends)
    return dict(start=first, end=last, gates=dict(Counter(kinds)))
