"""Read-only resource audit of a single complete V1 response and its input snapshot."""
from hashlib import sha256

TARGETS = ("sv", "v", "rtlil", "gates")


def digest(texts):
    return {key: sha256(text.encode()).hexdigest() for key, text in texts.items()}


def site(name, node, mapped, path, lines):
    span = node["at"]
    row, start, end = (span[k] for k in ("line", "column", "end_column"))
    if (mapped["source"] != span or not (1 <= row <= len(lines) and 1 <= start < end)
            or lines[row-1][start-1:end-1] != name):
        raise ValueError(f"wrong source attribution: {path}.{name}")
    return [row, start, end]


def count(resources):
    """An array and its registered read result occupy different state."""
    banks = [r for r in resources.values() if r["kind"] != "reg"]
    return dict(register_bits=sum(r["width"] for r in resources.values() if r["kind"] == "reg"),
                banks=len(banks), storage_bits=sum(b["width"] * b["depth"] for b in banks),
                read_register_bits=sum(b["width"] * b["latency"] for b in banks),
                reads=len(banks), writes=sum(b["writable"] for b in banks))


def inspect(unit, mapped, files, path):
    file = mapped["source"]
    if (unit.get("latch") or unit["format"] != "xdl-ir-v1" or unit["module"] != mapped["module"]
            or unit.get("source", file) != file or unit["parameters"] != mapped["parameters"]):
        raise ValueError(f"unsupported or inconsistent definition: {path}")
    lines = files[file].splitlines()
    result = {}
    for name, sig in unit["signals"].items():
        if sig["role"] != "register":
            continue
        loc = mapped["signals"][name]
        if loc["role"] != "reg" or loc["msb"] - loc["lsb"] + 1 != sig["width"]:
            raise ValueError(f"inconsistent register: {path}.{name}")
        result[name] = dict(kind="reg", width=sig["width"], at=site(name, sig, loc, path, lines))
    banks = unit.get("memories", {})
    if set(banks) != set(mapped.get("memories", {})):
        raise ValueError(f"bank set mismatch: {path}")
    for name, bank in banks.items():
        loc = mapped["memories"][name]
        fields = ("width", "depth", "image", "initial_sha256", "kind", "address_width")
        if (any(loc[k] != bank[k] for k in fields)
                or bool(loc.get("write")) != bool(bank.get("write"))
                or any(loc["read"][k] != bank["read"][k] for k in ("mode", "latency"))):
            raise ValueError(f"inconsistent memory: {path}.{name}")
        result[name] = dict(at=site(name, bank, loc, path, lines), writable=bool(bank.get("write")),
                            mode=bank["read"]["mode"], latency=bank["read"]["latency"],
                            **{k: bank[k] for k in fields})
    children = unit.get("instances", {})
    if set(children) != set(mapped.get("instances", {})):
        raise ValueError(f"instance set mismatch: {path}")
    for name, inst in children.items():
        loc = mapped["instances"][name]
        site(name, inst, loc, path, lines)
        if inst["definition"] != loc["definition"]:
            raise ValueError(f"wrong definition: {path}.{name}")
    return result


def collect(art, files, images, params, enabled=True):
    """Always check the files and outputs, optionally expand the graph by instance."""
    m, ir = art["netmap"], art["ir"]
    top = m["top"]
    outputs = digest({t: art[t] for t in TARGETS})
    if (m["format"] != "xdl-netmap-v1" or m["timing_files"] or m["sources"] != digest(files)
            or m.get("images", {}) != digest(images) or m["definitions"][top]["parameters"] != params
            or outputs != {t: rec["sha256"] for t, rec in m["outputs"].items()}):
        raise ValueError("stale input, map, parameter or hardware output")
    if not enabled:
        return outputs, None
    units = ir["definitions"] if ir["format"] == "xdl-project-v1" else {top: ir}
    if ir.get("top", top) != top or set(units) != set(m["definitions"]):
        raise ValueError("inconsistent project roots")
    paths, inventory, sources = {}, {}, {}
    pending = [(top, top)]
    while pending:
        path, key = pending.pop()
        if path in paths or m["paths"].get(path) != key:
            raise ValueError(f"wrong instance attribution: {path}")
        paths[path] = key
        unit = units[key]
        if key not in inventory:
            loc = m["definitions"][key]
            inventory[key] = inspect(unit, loc, files, path)
            sources[key] = loc["source"]
        pending.extend((f"{path}.{name}", inst["definition"])
                       for name, inst in unit.get("instances", {}).items())
    if paths != m["paths"] or set(inventory) != set(units):
        raise ValueError("unreachable path or definition")
    objects = {f"{path}.{name}": obj for path, key in paths.items()
               for name, obj in inventory[key].items()}
    return outputs, dict(top=top, paths=paths, sources=sources, inventory=inventory,
                         estimate=count(objects), files=m["sources"], images=digest(images),
                         params=params, outputs=outputs)


def changes(before, after):
    """Compare by path and name. Report source movements separately from changes of state."""
    def expand(report):
        return {f"{path}.{name}": (report["sources"][key], data)
                for path, key in report["paths"].items()
                for name, data in report["inventory"][key].items()}

    if before["top"] != after["top"]:
        raise ValueError("cannot compare different project roots")
    a, b = expand(before), expand(after)
    edits, moved = {}, []
    for name in sorted(a.keys() | b.keys()):
        old, new = a.get(name), b.get(name)
        if old == new:
            continue
        if old and new and old[1] | {"at": None} == new[1] | {"at": None}:
            moved.append(name)
        else:
            edits[name] = dict(before=old, after=new)
    inputs = {k: sorted(name for name in before[k].keys() | after[k].keys()
                        if before[k].get(name) != after[k].get(name))
              for k in ("files", "images", "params")}
    delta = {k: after["estimate"][k] - n for k, n in before["estimate"].items()}
    return dict(inputs=inputs, edits=edits, moved=moved, delta=delta)
