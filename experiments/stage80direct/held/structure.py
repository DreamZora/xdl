"""Verify actual bindings, drivers and single-bit state at the IR and netlist boundaries."""
from collections import Counter

from ...stage13.hardware import logic
from ...stage78lang.replay import require
from . import INPUTS, judge

LINKS = {
    "select": [
        ("current", "ma", "preview_ma", dict(words="amps", index="lamp")),
        ("duration", "us", "preview_us", dict(words="times", index="band")),
    ],
    "decode": [
        ("light", "lamps", "lamp_lines", dict(index="lamp")),
        ("exposure", "bands", "band_lines", dict(index="band")),
    ],
}


def structure(variant, ir, manifest, hashes, top_hash, supplement=False, original=False):
    files = {f["path"]: f["sha256"] for f in manifest["files"]}
    require(files.pop("Exposure.xdl") == top_hash and len(files)+1 == len(manifest["files"]), files)
    defs = ir.get("definitions", {"Exposure": ir})
    top = defs["Exposure"]
    inst = top.get("instances", {})
    if variant == "explicit":
        require(not files and not inst and not manifest.get("bindings"), "unexpected library")
    else:
        entry, = manifest["bindings"]
        require(entry["path"] == "lib/std/coding.xdl" and entry["key"] == "std.coding"
                and entry["local"] == "C", entry)
        for path, sha in files.items():
            require(path.startswith("lib/std/") and sha == hashes[path[4:]], path)
        verify_calls(variant, top, defs, files, supplement, original)
    regs = {f"{name}.{key}": pin["width"] for name, mod in defs.items()
            for key, pin in mod["signals"].items() if pin["role"] == "register"}
    require(regs == {"Exposure.lp": 1, "Exposure.bp": 1}, regs)
    for direction, expected in [("input", INPUTS), ("output", judge.WIDTH)]:
        require({p: v["width"] for p, v in top["signals"].items()
                 if v["direction"] == direction} == expected, direction)
    sizes = {name: len(m["nodes"]) for name, m in defs.items()}

    def expand(m):
        children = [expand(defs[sub["definition"]]) for sub in m.get("instances", {}).values()]
        return [1+sum(c[0] for c in children), len(m["nodes"])+sum(c[1] for c in children)]

    copies, nodes = expand(top)
    return dict(definitions=sizes, copies=copies, nodes=nodes, files=files,
                widest=max(n["width"] for m in defs.values() for n in m["nodes"]))


def verify_calls(variant, top, defs, files, supplement, original):
    select = variant == "select"
    target, port = ("XMux", "data_out") if select else ("XOneHotDecode", "one_hot")
    signals, nodes = top["signals"], top["nodes"]

    def ref(i):
        node = nodes[i]
        require(node["op"] == "ref", node)
        return node["signal"]

    require(len(top["instances"]) == 2, variant)
    for n, (inst, wire, pin, inputs) in zip((4, 3), LINKS[variant], strict=True):
        call = top["instances"][inst]
        child = defs[call["definition"]]
        path = "lib/std/"+target+".xdl"
        require(path in files and child["source"] == path and child["parameters"] ==
                (dict(N=n, W=8) if select else dict(N=n)), (path, n))
        require({k: ref(i) for k, i in call["inputs"].items()} == inputs, inst)
        if not original:
            check = defs[child["instances"]["check"]["definition"]]
            require(check["source"] == "lib/std/XIndexValid.xdl" and check["source"] in files
                    and check["parameters"] == dict(N=n), inst)
        require(ref(signals[wire]["bind"]) == inst+"."+port == call["outputs"][port], wire)
        drive = signals[pin]["drive"]
        if not select:
            mux = nodes[drive]
            require(mux["op"] == "mux" and ref(mux["args"][0]) == "pulse", pin)
            drive = mux["args"][1]
        require(ref(drive) == wire, pin)
    if supplement:
        ok = nodes[signals["ok"]["bind"]]
        require(ok["op"] == "&" and {ref(i) for i in ok["args"]} ==
                {k+".valid" for k in top["instances"]}, ok)


def netlist(module):
    for direction, pins in [("input", INPUTS), ("output", judge.WIDTH)]:
        require({k: len(p["bits"]) for k, p in module["ports"].items()
                 if p["direction"] == direction} == pins, direction)
    cost = logic(module)
    cells = Counter(cell["type"] for cell in module["cells"].values()
                    if cell["type"] != "$scopeinfo")
    require(cost["flops"] == 2 and sum(cells.values()) == cost["combinational"]+2, cells)
    return dict(**cost, cells=cells)
