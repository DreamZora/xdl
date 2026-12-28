"""Read the locations back from independently exported files and source bytes."""
import json

from ..n4a.hardware.structure import instances
from ..r8.hardware.remap import controls
from ..rtl_map.audit import audit, require, token
from ..stage7d.measure import digest
from ..stage8a.tracking import _contains, _locations
from . import FORMATS, OUTPUTS, SYSTEMS


def rtl_tokens(node, files, counts):
    if isinstance(node, list):
        for item in node:
            rtl_tokens(item, files, counts)
    elif isinstance(node, dict):
        for key, item in node.items():
            if key in files and isinstance(item, dict) and "line" in item:
                text = token(files[key], item).decode()
                require(text.strip() and "//" not in text and text == item.get("name", text),
                        f"{key} location {item}")
                counts[key] += 1
            else:
                rtl_tokens(item, files, counts)


def check_memory(unit, name, obj, nodes):
    bank = unit["memories"][name]
    require(bank["source"] == obj["at"] and all(bank[k] == obj[k] for k in
            ("width", "depth", "address_width", "image", "initial_sha256", "kind", "domain")), name)
    for access in ("read", "write"):
        ir, record = obj[access], bank[access]
        if ir is None:
            require(record is None, name)
            continue
        require(record["source"] == ir["at"], name)
        for pin in ("address", "enable", "data", "mask"):
            if ir.get(pin) is None:
                require(record.get(pin) is None, pin)
            else:
                require(record[pin]["source"] == nodes[ir[pin]]["at"], pin)
    nets = unit["netlists"]
    site = bank["rtlil"]
    cell = nets["rtlil"]["cells"][site["name"]]
    require(cell["type"] == "$mem_v2" and cell["line"] == site["line"]
            and cell["source"] == obj["at"], name)
    words = bank["gates"]["words"]
    require(len(words) == obj["depth"], f"{name} depth")
    for i, word in enumerate(words):
        key = f"xdl${name}${i}"
        wire = nets["gates"]["wires"][key]
        require(word == dict(name=key, line=wire["line"]) and wire["source"] == obj["at"]
                and (wire["lsb"], wire["msb"]) == (0, obj["width"]-1), key)
    return len(words)


def check_r8(src, unit, ir):
    expected = {d["reset"]["signal"]: d["at"] for d in unit.get("domains", {}).values()
                if d["reset"]["signal"] != "rst_n"}
    actual = {k: v["source"] for k, v in unit["signals"].items()
              if v.get("generated") == "synchronized_reset"}
    require(actual == expected, "generated reset inputs")
    stages = set()
    for name, signal in unit["signals"].items():
        if signal["role"] == "sync_level":
            meta = f"xdl${name}$meta"
            require(signal["synchronizer"]["stages"] == [meta, name], name)
            stages.add(meta)
    require(stages == {k for k, v in unit["generated"].items() if v["role"] == "sync_meta"},
            "synchronizer stages")
    for name, call in unit["instances"].items():
        original = ir["instances"][name]
        ports = set(original["outputs"]) | set(original["inputs"]) | set(original["controls"])
        pins = call["pins"]
        require(ports == {k for k, pin in pins.items() if not pin.get("generated")}, name)
        require(token(src, call["source"]).decode() == name, name)
        for port, pin in pins.items():
            expected = name if pin["direction"] == "output" or pin.get("generated") else port
            require(token(src, pin["source"]).decode() == expected, port)


def inspect(work, case, hashes):
    require({k: digest(work / k) for k in OUTPUTS} == hashes, "export identity")
    files = {k: (work / k).read_text() if k in FORMATS else json.loads((work / k).read_bytes())
             for k in OUTPUTS}
    rtl, netmap = files["map"], files["netmap"]
    project = json.loads((work / "project.json").read_bytes())
    image_files = {p.name: digest(p) for p in work.glob("*.hex")}
    images = {k: image_files[v["path"]] for k, v in project["images"].items()}
    sources = {p.name: digest(p) for p in work.glob("*.xdl")}
    require(netmap["format"] == "xdl-netmap-v1" and rtl["format"] == "xdl-rtl-map-v1"
            and rtl["sources"] == sources == project["sources"] and rtl["images"] == images
            and rtl["top"] == SYSTEMS[case] and rtl["timing"] == files["timing"], case)
    for key, value in rtl.items():
        if key != "format":
            _contains(netmap[key], value, key)

    outputs = {k: dict(sha256=hashes[k], lines=files[k].count("\n")) for k in FORMATS}
    require(netmap["outputs"] == outputs and rtl["outputs"] == {k: outputs[k] for k in ("sv", "v")},
            "output identity")
    ir = files["ir"]["definitions"]
    graph = {symbol: {k: v["definition"] for k, v in unit.get("instances", {}).items()}
             for symbol, unit in ir.items()}
    paths = instances(graph, SYSTEMS[case])
    require(netmap["paths"] == paths and netmap["definitions"].keys() == ir.keys(), case)
    locations = dict(sv=0, v=0)
    rtl_tokens(rtl["definitions"], {k: files[k].encode().splitlines() for k in locations}, locations)
    resets = {}
    if case == "r8":
        resets = controls(netmap["definitions"])
    else:
        audit(work, files)
    banks = {}
    for symbol, obj in ir.items():
        unit = netmap["definitions"][symbol]
        src = (work / unit["source"]).read_bytes().splitlines()
        require(obj["module"] == token(src, unit["at"]).decode(), symbol)
        require(graph[symbol] == {k: v["definition"] for k, v in unit["instances"].items()}, symbol)
        if case == "r8":
            check_r8(src, unit, obj)
        # IR includes synchronizer first stages. The RTL map records them as generated wires.
        signals = {k: v for k, v in unit["signals"].items() if v.get("generated") != "synchronized_reset"}
        signals.update({k: v for k, v in unit["generated"].items() if v["role"] == "sync_meta"})
        require(signals.keys() == obj["signals"].keys(), symbol)
        for name, sig in signals.items():
            ref = obj["signals"][name]
            require((sig["source"], sig["lsb"], sig["msb"]) == (ref["at"], 0, ref["width"]-1), name)
            if case == "r8" and sig["role"] != "sync_meta":
                require(token(src, sig["source"]).decode() == name.split(".")[0].split("$")[0], name)
        require(unit.get("memories", {}).keys() == obj.get("memories", {}).keys(), symbol)
        for name, bank in obj.get("memories", {}).items():
            banks[f"{symbol}.{name}"] = check_memory(unit, name, bank, obj["nodes"])
    for fmt in ("rtlil", "gates"):
        locations[fmt] = _locations(work, netmap, files[fmt], fmt, False)
    return dict(project=digest(work / "project.json"), definitions=len(ir), instances=len(paths),
                inputs=sources | image_files, locations=locations, banks=banks, resets=resets, outputs=outputs)
