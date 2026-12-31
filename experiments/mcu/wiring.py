"""Check MCU bus identity against the model, independently of generated XUMI."""
from itertools import zip_longest
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..axi_lite.faults import decoded_failure
from ..axi_lite.replay import wiring as core_wiring
from ..interconnect.model import MASTER, DEVICE
from ..interconnect.replay import binding_check
from ..stage5.runner import edit
from ..stage7a.runner import check_hierarchy, invoke, success
from .system import COMMAND, RESPONSE, design


def _topology(name):
    if name not in ("basic", "full", "moved", "scale", "scale_plus"):
        raise ValueError(f"unknown wiring profile {name}")
    graph = design(name)[1]
    return graph, [site for site in graph["Mcu"] if site not in ("soc", "bridge")]


def _at(unit, pos):
    return f"{unit['source']}:{pos['line']}:{pos['column']}"


def _endpoint(mapping, field, path="Mcu"):
    if not field:
        return "<missing>"
    defs = mapping["definitions"]
    unit = defs[mapping["paths"][path]]
    pin = field
    if "." in field:
        site, pin = field.split(".")
        unit = defs[unit["instances"][site]["definition"]]
    return f"{path}.{field} ({_at(unit, unit['signals'][pin]['source'])})"


def _port(signal, field, role, width, label):
    if (signal["role"], signal["msb"], signal["lsb"]) != (role, width-1, 0):
        raise ValueError(f"{label} expected {role}[{width}]")
    for fmt in ("v", "sv"):
        if signal[fmt]["name"] != field.replace(".", "$"):
            raise ValueError(f"{label} unexpected {fmt} name {signal[fmt]['name']}")


def _references(mapping, dst, record, want, path="Mcu"):
    for actual, expected in zip_longest(record["references"], want):
        if actual != expected:
            pos = record.get("actual", record["source"])
            unit = mapping["definitions"][mapping["paths"][path]]
            raise ValueError(f"{_at(unit, pos)} {_endpoint(mapping, dst, path)} "
                             f"expected {_endpoint(mapping, expected, path)}, "
                             f"got {_endpoint(mapping, actual, path)}")


def check(name, mapping, *, expected_graph=None):
    """Validate both named protocol bridges and every physical APB attachment."""
    graph, slots = _topology(name)
    if expected_graph is not None:
        graph = expected_graph
        slots = [p for p in graph["Mcu"] if p not in ("soc", "bridge")]
    defs = mapping["definitions"]
    check_hierarchy(defs, graph)
    if mapping["top"] != "Mcu":
        raise ValueError(f"expected Mcu top, got {mapping['top']}")
    pending = [("Mcu", "Mcu")]
    paths = {}
    while pending:
        path, module = pending.pop()
        paths[path] = module
        if mapping["paths"].get(path) != module:
            raise ValueError(f"{path} expected {module}")
        pending.extend((f"{path}.{child}", target) for child, target in graph[module].items())
    if paths != mapping["paths"]:
        raise ValueError(f"extra MCU endpoints {sorted(mapping['paths'].keys()-paths.keys())}")
    local = core_wiring(dict(mapping, top="CoreAxi"))
    fabric = binding_check("cpu", dict(mapping, top="CoreFabric"))
    unit = defs["Mcu"]

    def pin(site, field, width, src=None):
        dst = f"{site}.{field}"
        instance = unit["instances"][site]
        module = defs[instance["definition"]]
        label = _endpoint(mapping, dst)
        role = "input" if src else "output"
        _port(module["signals"][field], field, role, width, label)
        binding = instance["pins"].get(field)
        if not binding or binding["direction"] != role:
            raise ValueError(f"{label} expected {role} at {_at(unit, instance['source'])}")
        for fmt in ("sv", "v"):
            if binding[fmt]["name"] != field:
                raise ValueError(f"{label} unexpected {fmt} binding name")
        if src:
            _references(mapping, dst, binding, [src])
        else:
            if binding["wire"] != dst:
                raise ValueError(f"{label} wrong output wire {binding['wire']}")
            _port(unit["signals"][dst], dst, "instance_output", width, label)

    def driver(field, width, references, role="let"):
        signal = unit["signals"][field]
        _port(signal, field, role, width, _endpoint(mapping, field))
        binding = signal["drivers"]["bind" if role == "let" else "drive"]
        _references(mapping, field, binding, references)

    for site in graph["Mcu"]:
        for control in ("clk", "rst"):
            pin(site, control, 1, control)
    soc = defs["CoreFabric"]
    for prefix in ("m1_", "s0_", "s1_", "s2_"):
        for p, width in (MASTER | DEVICE).items():
            key = prefix+p
            if (p in MASTER) == (prefix == "m1_"):
                src = "bridge."+p if prefix == "s2_" else key
                pin("soc", key, width, src)
                port = soc["instances"]["fabric"]["pins"][key]
                _references(mapping, "fabric."+key, port, [key], "Mcu.soc")
            else:
                port = soc["signals"][key]["drivers"]["drive"]
                _references(mapping, key, port, ["fabric."+key], "Mcu.soc")
                pin("soc", key, width)
                driver(key, width, ["soc."+key], "output")
    for p, width in MASTER.items():
        pin("bridge", p, width, "soc.s2_"+p)
        box = defs["AxiApb"]["instances"]["box"]["pins"][p]
        _references(mapping, "box."+p, box, [p], "Mcu.bridge")
    for p, width in DEVICE.items():
        pin("bridge", p, width)
        driver("s2_"+p, width, ["bridge."+p], "output")
    for p, width in COMMAND.items():
        pin("bridge", p, width)
        driver(p, width, ["bridge."+p], "output")
    driver("local_addr", 32, ["bridge.paddr"])
    for site in slots:
        driver("select_"+site, 1, ["bridge.psel", "bridge.paddr"])
        for p, width in COMMAND.items():
            src = {"psel": "select_"+site, "paddr": "local_addr"}.get(p, "bridge."+p)
            pin(site, p, width, src)
        for p, width in RESPONSE.items():
            pin(site, p, width)
    for p, width in RESPONSE.items():
        refs = [ref for site in slots for ref in ("select_"+site, f"{site}.{p}")]
        if p == "pslverr":
            refs.extend(["bridge.psel", "bridge.penable"])
        driver("bus_"+p, width, refs)
        pin("bridge", p, width, "bus_"+p)
        driver(p, width, ["bus_"+p], "output")
    return dict(local_fields=local, fabric_bindings=fabric, axi_fields=len(MASTER | DEVICE),
                apb_slots=len(slots), apb_fields=len(slots)*len(COMMAND | RESPONSE),
                apb_remaps=len(slots)*2)


def decode(name, ir, *, extra_slots=(), bindings=None):
    """The source map lists references, not operators, masks or slot numbers."""
    _, slots = _topology(name)
    slots.extend(extra_slots)
    unit = ir["definitions"]["Mcu"]

    def expr(index):
        node = unit["nodes"][index]
        op = node["op"]
        if op == "ref":
            return node["signal"]
        if op == "const":
            return node["value"]
        args = [expr(child) for child in node["args"]]
        if op in ("slice", "bit_at"):
            return op, node["low"], node["width"], *args
        return op, *args

    def verify(field, want):
        signal = unit["signals"][field]
        got = expr(signal["bind"])
        if got != want:
            raise ValueError(f"{_at(unit, signal['at'])} Mcu.{field} expected {str(want)[:120]}, "
                             f"got {str(got)[:120]}")

    for key, expression in (bindings or {}).items():
        verify(key, expression)
    verify("local_addr", ("&", "bridge.paddr", 15))
    base = 0x2000 if name == "moved" else 0x1000
    for i, site in enumerate(slots):
        match = ("==", ("slice", 4, 28, "bridge.paddr"), base//16+i)
        verify("select_"+site, ("&", "bridge.psel", match))
    defaults = dict(pready=1, prdata=0, pslverr=("&", "bridge.psel", "bridge.penable"))
    for p, default in defaults.items():
        field = "bus_"+p
        index = unit["signals"][field]["bind"]
        for site in slots:
            mux = unit["nodes"][index]
            want = ["select_"+site, f"{site}.{p}"]
            if mux["op"] != "mux" or [expr(k) for k in mux["args"][:2]] != want:
                raise ValueError(f"{_at(unit, mux['at'])} Mcu.{field} expected mux arm {want}")
            index = mux["args"][2]
        if expr(index) != default:
            raise ValueError(f"Mcu.{field} expected default {default}, got {expr(index)}")
    for site, instance in unit["instances"].items():
        for p, index in instance["inputs"].items():
            node = unit["nodes"][index]
            if node["op"] != "ref":
                raise ValueError(f"{_at(unit, node['at'])} Mcu.{site}.{p} expected direct reference")
    return dict(base=base, selects=len(slots), reply_arms=len(slots)*len(RESPONSE))


def _swap_select(source, left, right):
    # Xumi lets are ordered. Move the later declaration before its new use.
    line = next(s for s in source.splitlines(True) if f"let select_{right} =" in s)
    text = edit(source, line, "")
    anchor = f"        let select_{left} ="
    text = edit(text, anchor, line+anchor)
    for src, dst in ((left, "placeholder"), (right, left), ("placeholder", right)):
        text = edit(text, f"psel = select_{src},", f"psel = select_{dst},")
    return text


def _swapped_returns(source, left, right, fields):
    for p in fields:
        for a, b in ((left, right), (right, left)):
            source = edit(source, f"select_{a} ? {a}.{p}", f"select_{a} ? {b}.{p}")
    return source


def faults(work: Path, name, command):
    """Mutate a materialized copy only, and revalidate the original map on exit."""
    path = work / "Mcu.xdl"
    original = path.read_text()

    def emit(fmt):
        return json.loads(success(invoke(work, command, "--emit", fmt)))

    mapping = emit("map")
    check(name, mapping)
    decode(name, emit("ir"))
    errors = {}
    stale_maps = 0
    with TemporaryDirectory(dir=work) as temp:
        saved = Path(temp).resolve() / "clean.json"
        saved.write_text(json.dumps(mapping))
        try:
            for kind, old, new, marker, dst, src in (
                ("missing", "awprot = soc.s2_awprot,", "", 'E_PORT: bridge missing inputs ["awprot"]',
                 "bridge.awprot", "soc.s2_awprot"),
                ("direction", "awvalid = soc.s2_awvalid,", "awready = soc.s2_awvalid,",
                 "E_PORT: AxiApb has no input awready", "bridge.awready", "soc.s2_awvalid"),
                ("apb_direction", "pwrite = bridge.pwrite,", "pready = bridge.pwrite,",
                 "E_PORT: ApbUart has no input pready", "uart.pready", "bridge.pwrite"),
                ("apb_width", "pstrb = bridge.pstrb,", "pstrb = bridge.pprot,",
                 "E_TYPE: expected Uint(4), got Uint(3)", "uart.pstrb", "bridge.pprot"),
            ):
                path.write_text(original.replace(old, new, 1))
                bad = invoke(work, command, "--emit", "map")
                site = dst.split(".")[0]
                expected = (marker, "Mcu."+site, mapping["paths"]["Mcu."+site]+".xdl:")
                if (bad.returncode != 1 or bad.stdout or not bad.stderr.startswith("Mcu.xdl:")
                        or not all(s in bad.stderr for s in expected)):
                    raise ValueError(f"{kind}: unexpected diagnostic {bad.stderr}")
                errors[kind] = (f"{bad.stderr.strip()} | {_endpoint(mapping, dst)} "
                                f"<- {_endpoint(mapping, src)}")

            def reject(kind, text, marker, *, numeric=False):
                nonlocal stale_maps
                path.write_text(text)
                changed = emit("map")
                stale = invoke(work, command, "--verify-map", saved)
                if stale.returncode != 1 or stale.stdout or "E_STALE_MAP" not in stale.stderr:
                    raise ValueError(f"{kind}: expected stale map, got {stale.stderr}")
                stale_maps += 1
                if numeric:
                    check(name, changed)
                    errors[kind] = decoded_failure(lambda: decode(name, emit("ir")), marker)
                else:
                    errors[kind] = decoded_failure(lambda: check(name, changed), marker)

            crossed = edit(original, "awaddr = soc.s2_awaddr,", "awaddr = soc.s2_araddr,")
            crossed = edit(crossed, "araddr = soc.s2_araddr,", "araddr = soc.s2_awaddr,")
            reject("address", crossed, "Mcu.bridge.awaddr")
            reject("select", _swap_select(original, "uart", "gpio"), "Mcu.uart.psel")
            reject("return", _swapped_returns(original, "uart", "gpio", ["prdata"]), "Mcu.bus_prdata")
            reject("mask", edit(original, "bridge.paddr & 15", "bridge.paddr & 31"),
                   "Mcu.local_addr", numeric=True)
            reject("alias", edit(original, "31, 4) == 257)", "31, 4) == 256)"),
                   "Mcu.select_gpio", numeric=True)
            if name == "scale":
                exchanged = _swap_select(original, "extra0", "extra1")
                reject("group", _swapped_returns(exchanged, "extra0", "extra1", RESPONSE),
                       "Mcu.extra0.psel")
        finally:
            path.write_text(original)
            success(invoke(work, command, "--verify-map", saved))
    return dict(diagnostics=errors, stale_maps=stale_maps, restored=True)
