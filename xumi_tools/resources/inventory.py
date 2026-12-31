"""Audit one V1 response. Count each instance, but inspect each definition only once."""

from collections import Counter
from hashlib import sha256
import json

from xumi_tools.ir import MODULE_FORMATS, PROJECT_FORMATS
from xumi_tools.project.sources import images_match


TARGETS = ("sv", "v", "rtlil", "gates")
FORMAT = "xumi-resources-v1"


def digest(value):
    if not isinstance(value, bytes):
        value = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    return sha256(value).hexdigest()


def counts(items):
    bits = Counter()
    banks = []
    for item in items.values():
        if item["kind"] in ("ram", "rom"):
            banks.append(item)
        else:
            bits[item["kind"]] += item["width"]
    state = dict(register_bits=bits["reg"], synchronizer_bits=bits["sync"],
                 reset_release_bits=bits["release"], latch_bits=bits["latch"],
                 storage_bits=sum(b["width"] * b["depth"] for b in banks),
                 read_register_bits=sum(b["width"] * b["latency"] for b in banks))
    return dict(**state, state_bits=sum(state.values()), banks=len(banks),
                read_ports=len(banks), write_ports=sum(b["writable"] for b in banks))


def memory(name, bank, loc, signals):
    fields = ("kind", "domain", "width", "depth", "address_width", "image", "initial_sha256")
    read, write = bank["read"], bank["write"]
    if (bank["kind"] not in ("ram", "rom") or any(bank[k] != loc[k] for k in fields)
            or any(read[k] != loc["read"][k] for k in ("mode", "result", "latency"))
            or bool(write) != bool(loc["write"])):
        raise ValueError(f"inconsistent memory: {name}")
    for side, port, pins in [("read", read, ("address", "enable")),
                             ("write", write, ("address", "enable", "data", "mask"))]:
        if port and (port["at"] != loc[side]["source"]
                     or any((port[p] is None) != (loc[side][p] is None) for p in pins)):
            raise ValueError(f"inconsistent {side} port: {name}")
    return dict(**{k: bank[k] for k in fields}, at=bank["at"], read_at=read["at"],
                read_domain=signals[read["result"]]["domain"], mode=read["mode"],
                latency=read["latency"], read_enable=read["enable"] is not None,
                writable=bool(write), write_at=write and write["at"],
                masked=bool(write and write["mask"] is not None))


def inspect(unit, mapped, lines):
    module = unit["module"]
    if (unit["format"] not in MODULE_FORMATS
            or any(unit[k] != mapped[k] for k in ("module", "parameters", "source", "at"))):
        raise ValueError(f"inconsistent definition: {module}")

    def check_site(name, node, loc):
        span = node["at"]
        row, start, end = (span[k] for k in ("line", "column", "end_column"))
        if (span != loc["source"] or not 1 <= row <= len(lines)
                or not 1 <= start < end <= len(lines[row-1]) + 1):
            raise ValueError(f"wrong source span: {module}.{name}")
        # Channel expansion and generated synchronizers point at their declarations.
        if "$" not in name and lines[row-1][start-1:end-1] != name:
            raise ValueError(f"wrong source token: {module}.{name}")

    items = {}
    for name, sig in unit["signals"].items():
        if sig["role"] != "register" and "follow" not in sig:
            continue
        loc = mapped["signals"].get(name) or mapped["generated"][name]
        check_site(name, sig, loc)
        if loc["msb"] - loc["lsb"] + 1 != sig["width"]:
            raise ValueError(f"wrong signal width: {module}.{name}")
        if "follow" in sig:
            kind = "latch"
        elif loc["role"] in ("sync_level", "sync_meta"):
            kind = "sync"
        elif loc["role"] == "reg":
            kind = "reg"
        else:
            raise ValueError(f"unrecognized register: {module}.{name}")
        items[name] = dict(kind=kind, width=sig["width"], at=sig["at"], domain=sig["domain"])

    # Reset-release shift registers exist in the generated mapping, outside IR signals.
    for name, loc in mapped["generated"].items():
        if loc["role"] == "release":
            items[name] = dict(kind="release", width=loc["msb"] - loc["lsb"] + 1,
                               at=loc["source"])
    # In a hierarchy, children may consume release signals generated once by the parent.
    domains = mapped.get("domains", unit["domains"])
    expected = sum((d["reset"] or {}).get("release_stages", 0) for d in domains.values())
    if sum(i["width"] for i in items.values() if i["kind"] == "release") != expected:
        raise ValueError(f"inconsistent reset release: {module}")

    for field in ("memories", "instances"):
        if unit.get(field, {}).keys() != mapped.get(field, {}).keys():
            raise ValueError(f"inconsistent {field}: {module}")
    for name, bank in unit.get("memories", {}).items():
        loc = mapped["memories"][name]
        check_site(name, bank, loc)
        items[name] = memory(f"{module}.{name}", bank, loc, unit["signals"])
    children = {}
    for name, inst in unit.get("instances", {}).items():
        loc = mapped["instances"][name]
        check_site(name, inst, loc)
        if inst["definition"] != loc["definition"]:
            raise ValueError(f"wrong child: {module}.{name}")
        children[name] = dict(definition=inst["definition"], at=inst["at"])
    return dict(module=module, parameters=unit["parameters"], source=unit["source"],
                at=unit["at"], items=items, local=counts(items), children=children)


def inventory(art, files, inputs):
    m, ir = art["netmap"], art["ir"]
    top = m["top"]
    outputs = {t: digest(art[t].encode()) for t in TARGETS}
    units = ir["definitions"] if ir["format"] in PROJECT_FORMATS else {top: ir}
    params = units[top]["parameters"]
    if (m["format"] != "xumi-netmap-v1" or m["sources"] != inputs["sources"]
            or not images_match(ir, m.get("images", {}), inputs["images"])
            or m["timing_files"] != inputs["timing"]
            or any(params[k] != v for k, v in inputs["params"].items())
            or outputs != {t: record["sha256"] for t, record in m["outputs"].items()}):
        raise ValueError("stale input, parameter, map or hardware output")
    if (ir.get("top", top) != top or units.keys() != m["definitions"].keys()
            or units[top]["source"] != inputs["top"]):
        raise ValueError("inconsistent project roots")

    paths, definitions = {}, {}
    total = Counter()
    pending = [(top, top)]
    while pending:
        path, key = pending.pop()
        if path in paths or m["paths"].get(path) != key:
            raise ValueError(f"incorrect instance mapping: {path}")
        paths[path] = key
        if key not in definitions:
            unit = units[key]
            definitions[key] = inspect(unit, m["definitions"][key], files[unit["source"]])
        definition = definitions[key]
        total.update(definition["local"])
        pending.extend((f"{path}.{name}", child["definition"])
                       for name, child in definition["children"].items())
    if paths != m["paths"] or definitions.keys() != units.keys():
        raise ValueError("unreachable path or definition")
    return dict(format=FORMAT, top=top, inputs=inputs, inputs_sha256=digest(inputs), parameters=params,
                outputs=outputs, netmap_sha256=digest(m), ir_sha256=digest(ir),
                paths=paths, definitions=definitions, estimate=dict(total))
