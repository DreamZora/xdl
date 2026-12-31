"""Check Xumi source locations, RTLIL memories and SG13G2 register connections."""
from collections import Counter
import json
import re
import shutil
from time import perf_counter

from ...stage7a.runner import invoke, success
from ...syntax.verify_rtl import run
from . import BUSES, paths, project


def export(work, unit, compiler):
    args = project(work, unit)
    clock = work/"base.xdlt"
    text = [f"timing for {unit} {{", "    clock clk = period(10ns)"]
    if unit == "TileQueue":
        for port, (direction, _) in BUSES.items():
            budget = "0.1ns max 0.2ns" if direction == "input" else "-0.05ns max 0.15ns"
            text.append(f"    {direction} {port} relative rising(clk) min {budget}")
    clock.write_text("\n".join(text + ["}", ""]))
    command = [compiler, *args, "--timing", clock.name]
    for fmt in ("rtlil", "timing", "netmap"):
        with (work/("design."+fmt)).open("w") as out:
            success(invoke(work, command, "--emit", fmt, output=out, timeout=120))
    meta = json.loads((work/"design.netmap").read_text())
    if meta["timing"] != json.loads((work/"design.timing").read_text()):
        raise ValueError("disagreeing timing snapshots")
    verify = ["--verify-map", "design.netmap", "--verify-rtlil", "design.rtlil"]
    checked = json.loads(success(invoke(work, command, *verify, timeout=120)))
    if checked != dict(ok=True, top=unit, verified=["map", "rtlil"]):
        raise ValueError("unverified mapping")
    # Keep both filenames and original RTLIL unchanged. Change only clock content.
    original = clock.read_text()
    try:
        clock.write_text(original.replace("10ns", "9ns"))
        result = invoke(work, command, *verify, timeout=120)
        if result.returncode == 0 or "E_STALE_MAP" not in result.stderr or "timing_files" not in result.stderr:
            raise ValueError("missing timing drift diagnostic")
        (work/"stale.log").write_text(result.stderr)
    finally:
        clock.write_text(original)
    return meta


def synth(work, unit, library):
    shutil.copyfile(library, work/"map.lib")
    script = ["read_rtlil design.rtlil", f"hierarchy -check -top {unit}", "write_json raw.json",
              f"synth -top {unit} -flatten -noabc", "check -assert", "scc -expect 0",
              "dfflibmap -liberty map.lib", "abc -exe yosys-abc -liberty map.lib",
              "clean", "rename -enumerate -pattern g%", "write_json cells.json",
              "write_verilog -noattr -simple-lhs mapped.v"]
    (work/"map.ys").write_text("\n".join(script)+"\n")
    start = perf_counter()
    log = run(work, "yosys", "-s", "map.ys", timeout=600)
    elapsed = perf_counter() - start
    (work/"map.log").write_text(log)
    return elapsed


def memory_shapes(work, meta, raw):
    unit = meta["top"]
    expected = {"Pe": {}, "TileQueue": {("TileQueue", f"{bank}{i}"): (2, None)
                                        for bank in ("act", "wt") for i in range(4)},
                "NativeMcu": {("BootRom", "cells"): (256, "code.hex"),
                              ("ScratchRam", "cells"): (256, "data.hex")}}[unit]
    actual = {}
    for module, definition in raw.items():
        for key, cell in definition["cells"].items():
            if cell["type"] != "$mem_v2":
                continue
            params = cell["parameters"]
            name = params["MEMID"].removeprefix("\\")
            depth, image = expected[module, name]
            mem = meta["definitions"][module]["memories"][name]
            ram = module != "BootRom"
            geometry = dict(SIZE=depth, WIDTH=32, OFFSET=0, RD_PORTS=1, RD_CLK_ENABLE=0,
                            WR_PORTS=int(ram), WR_CLK_ENABLE=int(ram))
            if (mem["rtlil"]["name"] != key or mem["kind"] != ("ram" if ram else "rom")
                    or (mem["depth"], mem["width"]) != (depth, 32)
                    or any(int(params[k], 2) != v for k, v in geometry.items())
                    or ram and (params["WR_CLK_POLARITY"] != "1" or
                                cell["connections"]["WR_CLK"] != definition["ports"]["clk"]["bits"])):
                raise ValueError(f"{module}.{name}: port mismatch")
            data = "x" * (depth*32)
            if image:
                words = (work/image).read_text().splitlines()
                data = "".join(f"{int(w, 16):032b}" for w in reversed(words))
            if len(data) != depth*32 or data != params["INIT"]:
                raise ValueError(f"{module}.{name}: image mismatch")
            actual[module, name] = dict(width=32, depth=depth, reads=1, writes=int(ram), image=image)
    if actual.keys() != expected.keys():
        raise ValueError("missing Xumi memory")
    return {f"{u}.{n}": row for (u, n), row in actual.items()}


def origin(meta, label):
    wire, index = label[:-1].rsplit("[", 1)
    path, _, signal = wire.rpartition(".")
    instance = meta["top"] + ("."+path if path else "")
    definition = meta["definitions"][meta["paths"][instance]]
    signal, bracket, slot = signal.partition("[")
    if bracket:
        obj = definition["memories"][signal]
        if int(slot.removesuffix("]")) >= obj["depth"]:
            raise ValueError(f"bad word {wire}")
        width = obj["width"]
        lines = {op: obj[op]["source"]["line"] for op in ("read", "write")}
        role = "ram"
    else:
        obj = definition["signals"][signal]
        width = obj["msb"]+1
        role = obj["role"]
        lines = {op: item["source"]["line"] for op, item in obj.get("drivers", {}).items()
                 if op in ("next", "drive")}
    if not 0 <= int(index) < width or role not in ("ram", "reg", "input", "output"):
        raise ValueError(f"unknown endpoint {label}")
    return dict(instance=instance, file=definition["source"], line=obj["source"]["line"],
                role=role, **lines)


def bind(work, meta, ff):
    unit = meta["top"]
    raw = json.loads((work/"raw.json").read_text())["modules"]
    memories = memory_shapes(work, meta, raw)
    arithmetic = {}
    if unit == "Pe":
        for name in ("Pe", "Mul8"):
            arithmetic[name] = dict(Counter(c["type"] for c in raw[name]["cells"].values()))
        if (meta["paths"]["Pe.mul"] != "Mul8" or arithmetic["Pe"].get("Mul8") != 1
                or arithmetic["Pe"].get("$add") != 1 or not arithmetic["Mul8"].get("$add")):
            raise ValueError("unrecognized MAC")
    top = json.loads((work/"cells.json").read_text())["modules"][unit]
    library = set(re.findall(r"^\s*cell\s*\((\w+)\)", (work/"map.lib").read_text(), re.M))
    cells = Counter()
    registers = {}
    for key, cell in top["cells"].items():
        kind = cell["type"]
        if kind == "$scopeinfo":
            continue
        if kind not in library:
            raise ValueError(f"unmodelled cell {kind}")
        cells[kind] += 1
        if kind != ff["cell"]:
            continue
        pins = cell["connections"]
        q, = pins[ff["output"]]
        if (type(q) is not int or q in registers or pins[ff["clock"]] != top["ports"]["clk"]["bits"]
                or len(pins[ff["data"]]) != 1):
            raise ValueError(f"{key}: wrong register shape or clock")
        registers[q] = key
    storage = set()
    for label, memory in memories.items():
        if not memory["writes"]:
            continue
        prefix = "scratch.cells" if unit == "NativeMcu" else label.split(".")[1]
        for slot in range(memory["depth"]):
            bits = top["netnames"][f"{prefix}[{slot}]"]["bits"]
            if len(bits) != 32 or len(set(bits)) != 32 or not registers.keys() >= set(bits) or storage.intersection(bits):
                raise ValueError(f"missing or aliased {prefix}[{slot}] state")
            storage.update(bits)
    aliases = {}
    for label in sorted({pin for pair in paths(unit) for pin in pair}):
        row = origin(meta, label)
        wire, index = label[:-1].rsplit("[", 1)
        if row["role"] in ("ram", "reg"):
            bit = top["netnames"][wire]["bits"][int(index)]
            row["cell"] = registers[bit]
        else:
            port = top["ports"][wire]
            if (port["direction"], len(port["bits"])) != BUSES[wire]:
                raise ValueError(f"wrong I/O shape for {label}")
        aliases[label] = row
    selected = [row["cell"] for row in aliases.values() if "cell" in row]
    if len(set(selected)) != len(selected):
        raise ValueError("aliased paths")
    resources = dict(cells=dict(cells), registers=len(registers), storage_registers=len(storage),
                     combinational=sum(cells.values())-len(registers), arithmetic=arithmetic, memories=memories)
    return resources, set(registers.values()), aliases
