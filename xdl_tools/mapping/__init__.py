"""Select the unchanged XDL RTLIL backend and check a trusted mapping profile."""
from collections import Counter, defaultdict
import re
import tomllib


def require(ok, message):
    if not ok:
        raise ValueError(message)


def profile(raw):
    """Only accept data tokens. No script fragments or user-selected output paths."""
    doc = tomllib.loads(raw.decode())
    require(set(doc) == {"version", "target", "synth", "options", "capabilities"}
            and type(doc["version"]) is int and doc["version"] == 1, "invalid target schema")
    require(re.fullmatch(r"[a-zA-Z0-9_.-]+", doc["target"])
            and re.fullmatch(r"synth_[a-zA-Z0-9_]+", doc["synth"]), "invalid target or pass")
    args = doc["options"]
    require(isinstance(args, list) and (not args or (len(args) == 2 and args[0] == "-device"
            and re.fullmatch(r"[a-zA-Z0-9_]+", args[1]))), "invalid device options")
    modes = {"product": {"umul", "smul"}, "ram": {"read_old", "read_new"}}
    caps = doc["capabilities"]
    require(isinstance(caps, dict) and caps.keys() <= modes.keys(), "unknown capability")
    names = set()
    for key, cap in caps.items():
        fields = {"cell", "output", "modes", "options", "shapes"}
        if key == "product":
            fields.add("sign_parameters")
        require(isinstance(cap, dict) and set(cap) == fields, f"invalid {key} fields")
        if key == "product":
            signs = cap["sign_parameters"]
            require(isinstance(signs, list) and len(signs) == len(set(signs)) == 2 and
                    all(re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", k) for k in signs),
                    "invalid sign parameters")
        require(all(re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", cap[k]) for k in ("cell", "output"))
                and cap["cell"] not in names, f"invalid {key} cell or output")
        names.add(cap["cell"])
        require(isinstance(cap["modes"], list) and cap["modes"] and set(cap["modes"]) <= modes[key],
                f"invalid {key} modes")
        require(isinstance(cap["options"], list) and all(re.fullmatch(r"-[a-z][a-z0-9_]*", flag)
                and flag not in ("-top", "-device") for flag in cap["options"]), "invalid option")
        require(isinstance(cap["shapes"], list) and cap["shapes"] and all(
            isinstance(row, list) and len(row) == 2 and all(type(n) is int and n > 0 for n in row)
            for row in cap["shapes"]), f"invalid {key} shapes")
    return doc


def choose(doc, kinds):
    """An explicit logic-only request has no requirements. Never downgrade a request."""
    require(len(set(kinds)) == len(kinds), "duplicate requirement")
    for key in kinds:
        require(key in doc["capabilities"], f"{doc['target']} lacks capability {key}")
    return "rtlil" if kinds else "gates"


def operations(ir, caps):
    """Count instantiated uses, even when a definition is shared."""
    if ir["format"] == "xdl-project-v1":
        top, definitions = ir["top"], ir["definitions"]
    else:
        top, definitions = ir["module"], {ir["module"]: ir}
    require(re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", top), "invalid top")
    result = {key: [] for key in caps}
    todo = [(top, top)]
    while todo:
        path, symbol = todo.pop()
        unit = definitions[symbol]
        require(unit["format"] == "xdl-ir-v1", "unknown IR")
        for name, child in unit.get("instances", {}).items():
            todo.append((path+"."+name, child["definition"]))

        def add(key, op, shape, at):
            cap = caps[key]
            require(op in cap["modes"] and shape in cap["shapes"],
                    f"unsupported {key} {op} {shape} at {path}")
            result[key].append(dict(instance=path, op=op, shape=shape, source=unit["source"], at=at))

        if "product" in caps:
            nodes = unit["nodes"]
            for node in nodes:
                if node["op"] in ("umul", "smul"):
                    widths = [nodes[i]["width"] for i in node["args"]]
                    require(len(widths) == 2 and sum(widths) == node["width"], "invalid product")
                    add("product", node["op"], widths, node["at"])
        if "ram" in caps:
            for mem in unit.get("memories", {}).values():
                require(mem["kind"] == "ram" and mem["write"], "cannot identify a ROM as RAM")
                add("ram", mem["read"]["mode"], [mem["width"], mem["depth"]], mem["at"])
    for key, rows in result.items():
        require(rows, f"no {key} in XDL")
    # Yosys discards source locations when packing RAM. Avoid ambiguous attribution.
    if "ram" in caps:
        require(len(result["ram"]) == 1, "expected a single RAM")
    return top, result


def word_shapes(raw, key):
    for cell in raw["cells"].values():
        params = cell["parameters"]
        if key == "product" and cell["type"] == "$mul":
            a, b, y, sa, sb = [int(params[k], 2) for k in (
                "A_WIDTH", "B_WIDTH", "Y_WIDTH", "A_SIGNED", "B_SIGNED")]
            require(a+b == y and sa == sb and sa in (0, 1), "wrong product mode or result width")
            yield ("smul" if sa else "umul", a, b)
        if key == "ram" and cell["type"] == "$mem_v2":
            require(int(params["WR_PORTS"], 2) == int(params["RD_PORTS"], 2) == 1,
                    "wrong memory ports")
            yield (int(params["WIDTH"], 2), int(params["SIZE"], 2))


def live_bits(net):
    """Reverse structural reachability. Sequential cells are traversed, not evaluated."""
    parents = defaultdict(set)
    for cell in net["cells"].values():
        pins = cell["connections"]
        inputs = {b for name, bits in pins.items() if cell["port_directions"][name] == "input"
                  for b in bits if type(b) is int}
        for name, bits in pins.items():
            if cell["port_directions"][name] == "output":
                for b in bits:
                    if type(b) is int:
                        parents[b].update(inputs)
    live = set()
    todo = [b for p in net["ports"].values() if p["direction"] == "output"
            for b in p["bits"] if type(b) is int]
    while todo:
        b = todo.pop()
        if b not in live:
            live.add(b)
            todo.extend(parents[b] - live)
    return live


def product_origins(raw, cells, cap):
    """Do not credit a DSP belonging to another operation."""
    origins = Counter()
    for c in raw["cells"].values():
        if c["type"] == "$mul":
            pos = c["attributes"]["src"].split("|")[0]
            origins[pos, int(c["parameters"]["A_SIGNED"], 2)] += 1
    for name, c in cells.items():
        sites = set(c["attributes"].get("src", "").split("|"))
        signs = {int(c["parameters"][k], 2) for k in cap["sign_parameters"]}
        found = [k for k, n in origins.items() if n and k[0] in sites and signs == {k[1]}]
        require(len(found) == 1, f"wrong product origin or sign: {name}")
        origins[found[0]] -= 1
    require(not any(origins.values()), "missing product origin")


def inspect(raw, net, rows, caps):
    def signature(m):
        return {k: (p["direction"], len(p["bits"])) for k, p in m["ports"].items()}

    require(signature(raw) == signature(net), "mapped interface changed")
    if not caps:
        require(not any(c["type"] in ("$mul", "$mem_v2") for c in raw["cells"].values()),
                "unexpected word operation in direct gates")
        return {}
    live = live_bits(net)
    result = {}
    for key, cap in caps.items():
        expected = Counter((r["op"], *r["shape"]) if key == "product" else tuple(r["shape"])
                           for r in rows[key])
        require(expected == Counter(word_shapes(raw, key)), f"missing or changed {key} in RTLIL")
        cells = {name: c for name, c in net["cells"].items() if c["type"] == cap["cell"]}
        require(len(cells) == len(rows[key]),
                f"{key} expected {len(rows[key])} {cap['cell']}, found {len(cells)}")
        if key == "product":
            product_origins(raw, cells, cap)
        output = cap["output"]
        result[key] = {}
        for name, cell in cells.items():
            require(cell["port_directions"].get(output) == "output", f"missing {name}.{output}")
            used = live.intersection(cell["connections"][output])
            require(used, f"disconnected {name}.{output}")
            result[key][name] = dict(pin=output, live_bits=len(used))
    return result
