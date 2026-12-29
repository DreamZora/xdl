"""Check the two local reset stages and the four two-stage domain crossings."""
import json
from collections import Counter
from .check import run


def inspect(work):
    # Flatten kept wrappers for connectivity only; count unmodified cells elsewhere.
    run(work, "yosys", "-qp", "read_json net.json; hierarchy -check -top Trial; "
        "setattr -unset keep_hierarchy; setattr -mod -unset keep_hierarchy; "
        "flatten; write_json flat.json")
    net = json.loads((work / "flat.json").read_text())["modules"]["Trial"]
    drivers = {}
    for cell in net["cells"].values():
        for name, direction in cell.get("port_directions", {}).items():
            if direction == "output":
                for bit in cell["connections"][name]:
                    drivers[bit] = cell
    outputs = {v["bits"][0] for v in net["ports"].values() if v["direction"] == "output"}
    clocks = {net["ports"][k]["bits"][0]: k for k in ("clk_src", "clk_dst")}

    def roots(bit):
        cell = drivers.get(bit)
        if not cell:
            return set()
        if "DFF" in cell["type"]:
            return {bit}
        return {source for pin, direction in cell["port_directions"].items() if direction == "input"
                for b in cell["connections"][pin] for source in roots(b)}

    ffs = {q: c["connections"] for q, c in drivers.items() if "DFF" in c["type"]}
    if Counter(ff["C"][0] for ff in ffs.values()) != {clk: 7 for clk in clocks}:
        raise ValueError("expected 7 registers on each clock")
    links = Counter()
    output_sources = set().union(*(roots(bit) for bit in outputs))
    for q, ff in ffs.items():
        clock = ff["C"][0]
        data = ff["D"][0]
        sources = roots(data)
        remote = [source for source in sources if ffs[source]["C"][0] != clock]
        if data not in ("0", "1") and not remote:
            continue
        if len(remote) > 1:
            raise ValueError("multiple asynchronous sources drive a single crossing")
        followers = [dest for dest in ffs.values() if q in roots(dest["D"][0])]
        if (len(followers) != 1 or followers[0]["C"][0] != clock or followers[0]["D"][0] != q
                or q in output_sources):
            raise ValueError("first-stage value consumed before a second local register")
        links[clocks[clock] + ("_cross" if remote else "_release")] += 1
    if links != {"clk_src_cross": 2, "clk_dst_cross": 2, "clk_src_release": 1, "clk_dst_release": 1}:
        raise ValueError(f"wrong synchronization topology: {links}")
    return links
