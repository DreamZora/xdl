"""Fixture adapter for one ideal clock. Audit only the synchronous reset D paths."""
from collections import Counter
from hashlib import sha256
import json
import tomllib

from extensions.ihp.sg13g2.engine.dual import intent, inventory, report
from extensions.ihp.sg13g2.engine.timing import mapping
from extensions.ihp.sg13g2.engine.timing.common import identity, ns
from extensions.ihp.sg13g2.engine.timing.sg13g2 import LIBRARIES, LIBRARY_PREFIX, TYPICAL
from xumi_tools.coverage import require
from xumi_tools.project import digest

from ..mac.oracle import INPUTS, OUTPUTS
from ..syntax.verify_rtl import run
from . import HERE


def constraints(meta, scene):
    timing = meta["timing"]
    clock, = timing["clocks"]
    require(clock["port"] == "clk" and clock["period_ns"] == "20" and clock["rise_ns"] == "0"
            and clock["fall_ns"] == "10" and timing["sta"] == "not_run", "wrong clock")
    entries = list(timing["io_budgets"])
    if scene:
        require(timing["unconstrained_io"] == ["rst"], "expected external reset limits")
        row = tomllib.loads((HERE/"scene.toml").read_text())["resets"]["rst"]
        entries.append(dict(port="rst", direction="input", reset=True, width=1, edge="rising", **row))
    else:
        require(not timing["unconstrained_io"], "missing reset limits")
    todo = INPUTS | OUTPUTS
    ports = {}
    for io in sorted(entries, key=lambda e: e["port"]):
        name = io["port"]
        require(name in todo and todo.pop(name) == io["width"] and io["clock"] == "clk"
                and io["direction"] == ("input" if name in INPUTS else "output")
                and io["edge"] == "rising" and io.get("reset", False) is (name == "rst"),
                f"unexpected port budget: {io}")
        for i in range(io["width"]):
            pin = name if io["width"] == 1 else f"{name}[{i}]"
            ports[pin] = dict(direction=io["direction"], clock="clk", reset=name == "rst",
                              min=ns(io["min_ns"]), max=ns(io["max_ns"]))
    require(not todo, f"missing {todo}")
    return dict(top="Mac2", ports=ports, chains=[], settings=dict(input_transition_ns="0.1",
                output_load_pf="0.05"), clocks=dict(clk=dict(period="20", rising="0", falling="10",
                                                            generated=False)))


def mapped(work, meta, graph, record):
    (work/"map.ys").write_text(mapping.script("Mac2"))
    run(work, "yosys", "-q", "-s", "map.ys")
    module = json.loads((work/"cells.json").read_bytes())["modules"]["Mac2"]
    result = inventory.inspect(module, meta, graph, record["clocks"], [], record["ports"])
    aliases = [entry["signal"] for entries in result["aliases"].values() for entry in entries]
    wanted = {f"Mac2.{child}.{name}[{i}]" for child in ("first", "second")
              for name, width in (("held", 8), ("activation", 8), ("result", 32)) for i in range(width)}
    require(len(aliases) == 96 and set(aliases) == wanted, "wrong mapped register provenance")
    require(Counter(result["sync_controls"].values()) == {"rst": 96}, "wrong reset sources")
    resets = [(a, b) for a, b in result["pairs"] if a == "rst"]
    require(len(resets) == 96 and {end for _, end in resets} == {r+"/D" for r in result["registers"]},
            "reset must reach every D pin exactly once")
    record["resources"] = dict(pairs=resets, registers=result["registers"])
    return dict(mapped=digest(work/"mapped.v"), cells=result["cells"], origins=identity(result["aliases"]),
                observed_pairs=len(resets), total_pairs=len(result["pairs"]))


def analyze(work, corner, lib, record, cut=False):
    (work/"view.lib").write_bytes(lib)
    script = intent.sdc(record)
    if cut:
        end = record["resources"]["pairs"][0][1]
        script += f"set_false_path -from [get_ports rst] -to [get_pins {end}]\n"
    (work/"design.sdc").write_text(script)
    files = {p: digest(work/p) for p in ("mapped.v", "design.sdc", "view.lib")}
    token, program = report.program(record, corner, files)
    (work/"check.tcl").write_text(program)
    log = run(work, "sta", "-no_init", "-no_splash", "-exit", "check.tcl")
    (work/"paths.log").write_text(log)
    rows = report.parse(log, (work/"effective.sdc").read_text(), record, corner,
                        token, (work/"precise.sdc").read_text())
    require(rows["observed"] == rows["expected"] == 192 and not rows["waived"], "missing paths")
    counts = Counter(p["mode"] for p in rows["points"] if p["status"] == "VIOLATED")
    return dict(slack_ns={mode: row["slack_ns"] for mode, row in rows["worst"].items()},
                checks=rows["observed"], violations=dict(counts), points=identity(rows["points"]))


def exercise(work, root, artifacts):
    libs = {}
    for name, checksum in LIBRARIES.items():
        library = root/f"{LIBRARY_PREFIX}{name}.lib"
        require(digest(library) == checksum, f"unexpected model {name}")
        libs[name] = library.read_bytes()
    results = {}
    for kind, build in artifacts.items():
        folder = work/kind
        folder.mkdir()
        (folder/"map.lib").write_bytes(libs[TYPICAL])
        (folder/"design.rtlil").write_text(build["rtlil"])
        meta = build["netmap"]
        record = constraints(meta, kind == "scene")
        trace = mapped(folder, meta, build["ir"], record)
        if results:
            require(trace == results["scene"]["mapping"], "timing edit changed mapped circuit")
        views = {}
        sdc = sha256(intent.sdc(record).encode()).hexdigest()
        for name, lib in libs.items():
            dest = folder/name
            dest.mkdir()
            (dest/"mapped.v").write_bytes((folder/"mapped.v").read_bytes())
            views[name] = analyze(dest, name, lib, record)
            require(digest(dest/"design.sdc") == sdc, "changed SDC")
            fail = {"setup": {"max": 96}, "hold": {"min": 96}}.get(kind, {})
            require(views[name]["violations"] == fail, f"{name} {kind}: {views[name]}")
        results[kind] = dict(mapping=trace, views=views, sdc=sdc)
        if kind == "candidate":
            require(results[kind] == results["scene"], "different STA after migration")
            try:
                analyze(folder, TYPICAL, libs[TYPICAL], record, cut=True)
            except ValueError as exc:
                require(str(exc).startswith("E_COVERAGE:"), str(exc))
                results[kind]["cut"] = str(exc)
            else:
                raise ValueError("reset false path was missed")
    return results
