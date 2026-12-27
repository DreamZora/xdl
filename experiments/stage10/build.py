"""Freeze source and package inputs, export both paths, map once per path."""
from collections import Counter
import json
from pathlib import Path
import shutil

from ..project_manifest.__main__ import snapshot
from ..project_manifest.targets import resolve
from ..stage7a.runner import check_ports, invoke, success
from ..stage7d.measure import digest
from ..sta_probe.ihp.check import CASES
from ..syntax.verify_rtl import run
from . import FORMATS, PROJECT, REGISTERS
from .constraints import emit


def libraries(folder, device):
    if device["corners"] != [name for name, *_ in CASES]:
        raise ValueError("missing or unexpected Liberty corner")
    if (device["time_unit"], device["capacitance_unit"]) != ("ns", "pF"):
        raise ValueError("expected ns and pF")
    result = {}
    for name, expected, *_ in CASES:
        path = folder / f"sg13g2_stdcell_{name}.lib"
        if digest(path) != expected:
            raise ValueError(f"wrong Liberty for {name}")
        result[name] = path
    return result


def export(work, compiler, inputs, target, tight):
    files = inputs["timing"].copy()
    if tight:
        files[files.index("p10.xdlt")] = target.toolchain.files["tight"].name
    label = "tight" if tight else "base"
    command = [compiler, inputs["source"]]
    for timing in files:
        command.extend(["--timing", timing])

    def call(*options):
        return success(invoke(work, command, *options))

    metadata = json.loads(call("--emit", "netmap"))
    timing = json.loads(call("--emit", "timing"))
    if metadata["timing"] != timing or timing["instance"] != "PipeAdd":
        raise ValueError("different timing snapshot")
    for fmt in FORMATS:
        path = work / f"design.{fmt}"
        code = call("--emit", fmt)
        if tight and path.read_text() != code:
            raise ValueError(f"timing-only edit changed {fmt}")
        path.write_text(code)
    mapping = label + ".netmap"
    (work / mapping).write_text(json.dumps(metadata, indent=2)+"\n")
    verified = json.loads(call("--verify-map", mapping, "--verify-v", "design.v",
                               "--verify-rtlil", "design.rtlil"))
    if not verified["ok"] or sorted(verified["verified"]) != ["map", "rtlil", "v"]:
        raise ValueError("missing artifact verification")
    for dialect in ("sdc", "xdc"):
        text = emit(timing, dialect, target.toolchain.config["source_edges"])
        (work / f"{label}.{dialect}").write_text(text)
    return metadata


def prepare(folder, compiler):
    work, inputs = snapshot(PROJECT, folder)
    target = resolve(work / PROJECT.name)
    command = [compiler, inputs["source"]]
    domain, = json.loads(success(invoke(work, command, "--emit", "ir")))["domains"].values()
    if domain["edge"] != "rising" or domain["reset"] is not None or domain["clock"] != "clk":
        raise ValueError(f"unsupported domain {domain}")
    events = success(invoke(work, command, "--events", inputs["tests"]["events"]))
    if json.loads(events.splitlines()[-1]) != dict(checked=6, events=6, engine="interpreter", status="ok"):
        raise ValueError("event smoke test incomplete")
    base = export(work, compiler, inputs, target, False)
    tight = export(work, compiler, inputs, target, True)
    if (base["definitions"] != tight["definitions"]
            or base["timing"]["io_budgets"] != tight["timing"]["io_budgets"]):
        raise ValueError("changed more than the clock")
    return work, target, inputs, base


def bind(top, metadata, primitive):
    """Match each logical bit by Q connectivity, not a cell enumeration order."""
    check_ports(top, dict(clk=1, lhs=4, rhs=4), dict(sum=5))
    registers = {}
    for key, cell in top["cells"].items():
        if cell["type"] != primitive["cell"]:
            continue
        pins = cell["connections"]
        if (pins[primitive["clock"]] != top["ports"]["clk"]["bits"]
                or any(pins[k] != [v] for k, v in primitive["inactive"].items())):
            raise ValueError(f"{key}: wrong clock or active control")
        q, = pins[primitive["output"]]
        if type(q) is not int or q in registers:
            raise ValueError("not a unique state bit")
        registers[q] = (key, pins[primitive["data"]])
    if len(registers) != sum(REGISTERS.values()):
        raise ValueError("wrong register count")
    signals = metadata["definitions"]["PipeAdd"]["signals"]
    aliases, used = {}, set()
    for reg, width in REGISTERS.items():
        sig = signals[reg]
        bits = top["netnames"][reg]["bits"]
        if sig["role"] != "reg" or len(bits) != width or sig["msb"]+1 != width:
            raise ValueError(f"{reg}: register width or role changed")
        for index, bit in enumerate(bits):
            label = f"{reg}[{index}]"
            if bit not in registers or bit in used:
                raise ValueError(f"{label}: aliased or missing register")
            used.add(bit)
            cell, data = registers[bit]
            pin = {"left": "lhs", "right": "rhs", "total": "sum"}[reg]
            if ([bit] if reg == "total" else data) != [top["ports"][pin]["bits"][index]]:
                raise ValueError(f"{label}: wrong connection to {pin}")
            aliases[label] = dict(cell=cell, launch=cell+"/"+primitive["output"],
                                  capture=cell+"/"+primitive["data"], declaration=sig["source"],
                                  driver=sig["drivers"]["next"]["source"])
    return aliases


def map_design(work, fmt, typical, metadata, primitive):
    folder = work / fmt
    folder.mkdir()
    shutil.copyfile(typical, folder / "map.lib")
    if fmt == "v":
        run(work, "iverilog", "-g2001", "-tnull", "design.v")
        read = "read_verilog ../design.v"
    else:
        read = "read_rtlil ../design.rtlil"
    # Old OpenSTA cannot parse concatenated LHS assignments. Keep the logical
    # names but give private cells stable names in both JSON and Verilog.
    script = (f"{read}; synth -top PipeAdd -flatten -noabc; check -assert; scc -expect 0; "
              "dfflibmap -liberty map.lib; abc -exe yosys-abc -liberty map.lib; "
              "clean; rename -enumerate -pattern g%; write_json cells.json; "
              "write_verilog -noattr -simple-lhs mapped.v")
    (folder / "map.ys").write_text(script+"\n")
    (folder / "map.log").write_text(run(folder, "yosys", "-s", "map.ys"))
    top = json.loads((folder / "cells.json").read_text())["modules"]["PipeAdd"]
    aliases = bind(top, metadata, primitive)
    # Independent arithmetic, actual mapped file, functional models from Liberty.
    run(folder, "yosys", "-q", "-p", "read_liberty -ignore_miss_func map.lib; write_verilog -noattr cells.v")
    run(folder, "iverilog", "-g2001", "-tnull", "cells.v", "mapped.v")
    run(folder, "iverilog", "-g2012", "-s", "tb", "-o", "sim", "cells.v", "mapped.v",
        str(Path(__file__).with_name("adder_tb.sv")))
    if "checked 256 sums" not in run(folder, "vvp", "sim").splitlines():
        raise ValueError("incomplete mapped arithmetic test")
    return dict(aliases=aliases, cells=dict(Counter(c["type"] for c in top["cells"].values())),
                netlist=digest(folder / "mapped.v"), source=digest(work / f"design.{fmt}"),
                sums=256)
