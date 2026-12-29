"""Replay each fresh output, then verify its storage or synchronizer structure."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from experiments.rtl_map.audit import require
from experiments.stage5.runner import edit
from experiments.stage6b import runner as level
from experiments.stage7a.runner import check_hierarchy, check_ports, invoke, success
from experiments.stage8a.clocks_check import check_clock
from experiments.stage8b.hardware.audit import shape
from experiments.stage8b.hardware.runner import replay as replay_table
from experiments.stage8b.simulation.runner import events
from experiments.stage8b.storage.oracle import Case
from experiments.stage8c import bench
from experiments.stage8c.hardware import FILES, replay as replay_channels
from experiments.stage8c.structure import check_store
from experiments.stage13.hardware import logic
from experiments.stage46e.hardware import mapped
from experiments.syntax.verify_rtl import check_language, run, yosys_read

from .project import CROSSINGS, LEVEL, TABLES, names
from .ram import HERE, LIB


def synthesize(work, top, fmt):
    if fmt in ("sv", "v"):
        check_language(work, fmt)
        read = yosys_read(fmt) + "; proc"
        inspect = "opt; memory_share; memory_collect; opt_clean"
        original = FILES[fmt]
    else:
        read = "read_rtlil " + FILES[fmt]
        inspect = "write_verilog -noattr raw.v"
        original = "raw.v"
    run(work, "yosys", "-q", "-p",
        f"{read}; hierarchy -check -top {top}; check -assert; design -save start; "
        f"{inspect}; check -assert; write_json raw.json; design -load start; "
        f"synth -flatten -noabc -top {top}; check -assert; scc -expect 0; "
        "select -assert-none t:$mem*; write_json mapped.json; write_verilog -noattr mapped.v",
        timeout=120)
    if original == "raw.v":
        check_language(work, "v", "raw")
    check_language(work, "v", "mapped")
    return original


def storage(c, raw, fmt):
    depths = []
    lanes = 0
    for module in raw.values():
        for cell in module["cells"].values():
            if cell["type"] == "$_DFFE_PP_":
                lanes += 1
            if cell["type"] != "$mem_v2":
                continue
            depths.append(int(cell["parameters"]["SIZE"], 2))
            pins = cell["connections"]
            if c in TABLES:
                bank = SimpleNamespace(width=c.width, depth=depths[-1])
                require(shape(bank, dict(cells={"ram": cell}, ports=module["ports"])) == 0,
                        "unplanned read register")
                require(len(set(pins["WR_EN"])) == c.width, "duplicated mask enables")
            else:
                # The FIFO is either local or in the queue instance.
                clock = module["ports"].get(c.clocks[0], module["ports"].get("clk_src"))
                check_store(cell, c, clock["bits"])
    wanted = [c.depth] if c in CROSSINGS else sorted([c.low, c.high])
    if fmt == "gates":
        require(not depths and lanes == c.depth*c.width, "wrong bit storage count")
    else:
        require(sorted(depths) == wanted, "missing or duplicated storage")
    return sorted(depths)


def replay_level(work, rows, original, first):
    # Compare the whole prefix with exactly the pre-registered final bit changed.
    if first:
        n, signal, expected, actual = first
        ins, pins = rows[-1]
        require(len(rows) == n and pins[signal] == expected, "bad fault expectation")
        rows = (*rows[:-1], (ins, pins | {signal: actual}))
    case = SimpleNamespace(top=LEVEL.top, inputs=LEVEL.inputs, outputs=LEVEL.outputs, events=rows)
    (work / "tb.sv").write_text(level.bench(case))
    for path in (original, "mapped.v"):
        run(work, "iverilog", "-g2012", "-s", "tb", "-o", "sim", path, "tb.sv")
        level.verify_rtl(case, run(work, "vvp", "sim"), False)


def hardware(work, c, mode, rows, first):
    if c in CROSSINGS:
        bench.prepare(work, c, rows)
    stats = {}
    for fmt in FILES:
        if c in CROSSINGS:
            replay_channels(work, c, rows, fmt, first)
        else:
            original = synthesize(work, c.top, fmt)
            if c == LEVEL:
                replay_level(work, rows, original, first)
            else:
                replay_table(work, c, rows, original, first)
        if first:
            continue
        raw = json.loads((work / "raw.json").read_text())["modules"]
        check_hierarchy(raw, names(c, mode), netlist=True)
        net = json.loads((work / "mapped.json").read_text())["modules"]
        require(set(net) == {c.top}, "extra flattened modules")
        result = logic(net[c.top])
        if c == LEVEL:
            # Yosys emits a non-logic provenance marker when flattening child scopes.
            cells = net[c.top]["cells"]
            for name, cell in list(cells.items()):
                if cell["type"] == "$scopeinfo":
                    require(not cell["connections"], "unexpected pin on a scope marker")
                    del cells[name]
            check_clock(c, net, fmt, mapped=True)
        else:
            result["memory_depths"] = storage(c, raw, fmt)
            if c in TABLES:
                check_ports(net[c.top], dict(clk=1, **c.ports[0]), c.ports[1])
            else:
                result["synchronizers"] = mapped(net[c.top], c, mode != "inline")
        stats[fmt] = result
    return stats


def forwarding(compiler):
    """Separate the invalid-address guard from the valid same-address bypass."""
    ram = Case("read_new", 8, 3)
    rows = ram.rows()
    top = SimpleNamespace(name="Forward", top="Forward", ports=ram.ports)
    source = (HERE / "Forward.xdl").read_text()
    # This case drives a full write and read at the unused address code.
    bad = next(i for i, r in enumerate(rows, 1) if r["inputs"]["raddr"] == ram.depth)
    expected = (bad, "after", "q", "00000000", "11111111")
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        cmd = [compiler, "Forward.xdl", "--library-root", LIB, "-P", "W=8", "-P", "D=3"]
        costs = {}
        for failure in (None, expected):
            text = edit(source, " & (raddr <= D - 1)", "") if failure else source
            (work / cmd[1]).write_text(text)
            events(work, cmd, rows, ram.ports[1], expected=failure)
            for fmt, path in FILES.items():
                success(invoke(work, cmd, "--emit", fmt, "-o", path))
                original = synthesize(work, top.name, fmt)
                replay_table(work, top, rows, original, failure)
                if not failure:
                    net = json.loads((work / "mapped.json").read_text())["modules"]
                    costs[fmt] = logic(net[top.name])
        (work / cmd[1]).write_text(source)
        events(work, cmd, rows[:bad], ram.ports[1])
    return dict(samples=len(rows), invalid_forward=expected, cost=costs)
