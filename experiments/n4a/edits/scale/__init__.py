"""A compact shared tree with independently driven lanes, clocked leaves and real data paths."""
from collections import Counter
from functools import cache
from types import SimpleNamespace

from ....stage6a.oracle import vectors_text

TOP = "Tree"
SIZES = (1000, 10000, 100000, 1000000)


def layout(total, mixed):
    sizes = [1]
    while 2*sizes[-1]+3 <= total//12:
        sizes.append(2*sizes[-1]+3)
    lanes = []
    for level in reversed(range(len(sizes))):
        repeat, total = divmod(total, sizes[level])
        for _ in range(repeat):
            lanes.append((level, len(lanes) % 16 + 1 if mixed else 8))
    return lanes


def unit(name, body):
    return f"""module {name}[W: pos = 8](
    in clk: clock, in rst: bit, in x: uint[W], out y: uint[W]
) {{
    sync rising(clk) reset high(rst) {{
{body}
    }}
}}
"""


def inst(alias, kind, arg, width="W"):
    return f"        inst {alias} = {kind}[W = {width}](clk = clk, rst = rst, x = {arg})"


def circuit(lanes, swap=False):
    files = {"Node0.xum": unit("Node0", """        reg q: uint[W] = 0
        next q = x
        drive y = q""")}
    for level in range(1, max(n for n, _ in lanes)+1):
        relay = f"Relay{level}"
        node = f"Node{level}"
        files[relay+".xum"] = unit(relay, inst("s", f"Node{level-1}", "x")+"\n        drive y = s.y")
        files[node+".xum"] = unit(node, "\n".join([
            inst("a", relay, "x"), inst("b", relay, "x ^ 1"),
            "        drive y = a.y & (b.y ^ 1)"]))
    pins = ["in clk: clock", "in rst: bit"]
    calls, drives = [], []
    for i, (level, width) in enumerate(lanes):
        pins.extend((f"in x{i}: uint[{width}]", f"out y{i}: uint[{width}]"))
        other = 1 if lanes[0][1] == lanes[1][1] else 16
        peer = other-i if swap and i in (0, other) else i
        calls.append(inst(f"p{i}", f"Node{level}", f"x{peer}", width))
        drives.append(f"        drive y{i} = p{i}.y")
    files["Tree.xum"] = "\n".join(["module Tree(", "    "+",\n    ".join(pins), ") {",
        "    sync rising(clk) reset high(rst) {", *calls, *drives, "    }", "}", ""])
    return files


def stimulus(lanes):
    rows = []
    previous = None
    for n in range(10):
        pins = dict(rst=int(n in (0, 8)))
        after = {}
        for i, (_, width) in enumerate(lanes):
            word = ((i >> (n-1)) & 1) if 1 <= n <= 6 else (1 << width)-1
            pins[f"x{i}"] = word
            after[f"y{i}"] = 0 if pins["rst"] else word
        rows.append((pins, after, previous))
        previous = after
    return rows, vectors_text(SimpleNamespace(vectors=rows))


def estimate(lanes):
    leaves = sum(1 << n for n, _ in lanes)
    forks = leaves - len(lanes)
    copies = Counter({TOP: 1})
    for level, width in lanes:
        for d in range(level+1):
            copies[f"Node{d}$W${width}"] += 1 << (level-d)
            if d:
                copies[f"Relay{d}$W${width}"] += 2 << (level-d)
    return dict(children=leaves+forks*3, leaves=leaves, depth=1+2*max(n for n, _ in lanes),
                register_bits=sum(w << n for n, w in lanes), roots=len(lanes),
                records=9*leaves + 32*forks + 5*len(lanes) + 3,
                specializations=len(copies), copies=copies)


def inventory(ir):
    """Fold exported definition edges. No generator dimensions participate."""
    units = ir["definitions"]

    @cache
    def cost(name):
        d = units[name]
        signals, nodes, children = d["signals"], d["nodes"], d.get("instances", {})
        regs = [s["width"] for s in signals.values() if s["role"] == "register"]
        counts = Counter(children=0, depth=0, nodes=len(nodes), signals=len(signals),
                         register_bits=sum(regs), leaves=len(regs), path_bytes=0,
                         name_bytes=sum(len(s) for s in signals) +
                                    sum(len(n["signal"]) for n in nodes if n["op"] == "ref"))
        copies = Counter({name: 1})
        depth = 0
        for alias, child in children.items():
            subtree, subcopies = cost(child["definition"])
            copies.update(subcopies)
            counts.update(subtree)
            counts["children"] += 1
            counts["name_bytes"] += (len(alias)+1)*subtree["records"]
            counts["path_bytes"] += (len(alias)+1)*(subtree["children"]+1)
            depth = max(depth, subtree["depth"]+1)
        counts["depth"] = depth
        counts["records"] = 1 + counts["children"] + counts["nodes"] + counts["signals"]
        return counts, copies

    counts, copies = cost(TOP)
    counts["path_bytes"] += len(TOP)*counts["children"]
    return dict(counts, copies=copies, specializations=len(units),
                roots=len(units[TOP]["instances"]))
