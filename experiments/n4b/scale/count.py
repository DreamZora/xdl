"""Independent generator inventory and a fold over real IR records."""
from collections import Counter
from functools import cache
from hashlib import sha256

from . import BANK, TOP, generate, layout


def inventory(n, graph, ir):
    units = ir["definitions"]
    sizes = layout(n)
    expected = graph | {TOP: {f"p{i}": f"Bank{width}" for i, width in enumerate(sizes)}}
    for width in set(sizes):
        expected[f"Bank{width}"] = {f"p{i}": generate.TOP for i in range(width)}
    calls = {k: {a: b["definition"] for a, b in d.get("instances", {}).items()}
             for k, d in units.items()}
    if ir["top"] != TOP or calls != expected:
        raise ValueError("wrong reachable instance types")

    def offset(d, index):
        node = d["nodes"][index]
        if node["op"] == "ref" and node["signal"] == "origin":
            return 0
        if node["op"] == "+%":
            left, right = node["args"]
            if d["nodes"][right]["op"] == "const":
                return offset(d, left)+d["nodes"][right]["value"]
        raise ValueError("unexpected origin path")

    def verify(d, alias, out, src, port):
        call = d["instances"][alias]
        if call["controls"] != dict(clk="clk", rst="rst"):
            raise ValueError("wrong clock binding")
        for name in ("scan", "scan_addr"):
            if d["nodes"][call["inputs"][name]]["signal"] != name:
                raise ValueError("wrong scan binding")
        if d["nodes"][d["signals"][out]["drive"]]["signal"] != f"{alias}.{src}":
            raise ValueError(f"wrong port {out}")
        return offset(d, call["inputs"][port])

    for i in range(n):
        b, lane = divmod(i, BANK)
        bank = units[f"Bank{sizes[b]}"]
        origin = verify(units[TOP], f"p{b}", f"y{i}", f"y{lane}", "origin")
        slot = verify(bank, f"p{lane}", f"y{lane}", "tap", "slot")
        if origin+slot != i:
            raise ValueError(f"wrong slot {i}")

    @cache
    def cost(k):
        d = units[k]
        s, nodes, m = d["signals"], d["nodes"], d.get("memories", {})
        counts = Counter(signals=len(s), nodes=len(nodes), memories=len(m), definitions=1,
                         registers=sum(v["width"] for v in s.values() if v["role"] == "register"),
                         memory_bits=sum(v["depth"]*v["width"] for v in m.values()),
                         names=sum(map(len, s))+sum(len(v["signal"]) for v in nodes if v["op"] == "ref")
                         + sum(len(a)+len(v["read"]["result"]) for a, v in m.items()))
        for alias, child in calls[k].items():
            sub = cost(child)
            counts.update(sub)
            counts["names"] += (len(alias)+1)*sub["records"]
        counts["records"] = sum(counts[k] for k in ("signals", "nodes", "memories", "definitions"))
        return counts

    counts = cost(TOP).copy()
    counts["children"] = counts.pop("definitions")-1
    paths = {}
    clocked = set()

    def visit(k, path):
        paths[path] = k
        if k != TOP and units[k]["signature"]["domains"]:
            clocked.add(path)
        for alias, child in expected[k].items():
            visit(child, path+"."+alias)

    visit(TOP, TOP)
    if (len(paths) != counts["children"]+1 or counts["children"] != 65*n+len(sizes)
            or counts["records"] != 11830*n+9*len(sizes)+4 or counts["memories"] != 13*n):
        raise ValueError(f"unexpected scale {n}: {counts}")
    counts.update(path_bytes=sum(map(len, paths))-len(TOP), depth=max(k.count(".") for k in paths),
                  clock_bindings=len(clocked), clock_fanout=max(sum(bool(units[c]["signature"]["domains"])
                  for c in children.values()) for children in calls.values()))
    stats = dict(counts, specializations=len(units), slots=n, banks=len(sizes),
                 paths_sha256=sha256("".join(f"{k} {v}\n" for k, v in sorted(paths.items())).encode()).hexdigest())
    return stats, paths, clocked


def simulation_records(stats, paths, ir):
    """Retain all paths, references and ports; literals live once per specialization."""
    copies = Counter(paths.values())
    shared = sum((copies[name] - 1) * sum(node["op"] == "const" for node in unit["nodes"])
                 for name, unit in ir["definitions"].items())
    return stats["records"] - shared
