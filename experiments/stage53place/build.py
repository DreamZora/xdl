"""Generate eight baseline and Booth mappings and compare free and fixed placements."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from . import HERE, MODES, SEEDS, SOURCE, TEMPERATURE, script
from .replay import packed
from ..rtl_map.audit import require
from ..stage7d.measure import digest
from ..stage52pipe.__main__ import evidence
from ..stage52pipe.check import timing
from ..stage53logic import BASE, COUNT
from ..stage53logic.replay import interpreter, mapped
from ..syntax.verify_rtl import run


def registers(module):
    cells = list(module["cells"].values())
    sizes = Counter(c["type"] for c in cells)
    require(set(sizes) <= {"SB_LUT4", "SB_CARRY", "SB_DFFSR"} and sizes["SB_DFFSR"] == 32,
            "unexpected mapped primitives")
    ports = {n: port["bits"] for n, port in module["ports"].items()}
    internal = module["netnames"]
    flops = {}
    for cell in cells:
        if cell["type"] != "SB_DFFSR":
            continue
        wires = cell["connections"]
        require(wires["C"] == ports["clk"] and wires["R"] == ports["rst"], "clock/reset changed")
        q, = wires["Q"]
        d, = wires["D"]
        require(isinstance(d, int) and q not in flops, "constant input or duplicate output")
        flops[q] = d
    for reg, port in (("x", "a"), ("y", "b")):
        require([flops[q] for q in internal[reg]["bits"]] == ports[port], "input register moved")
    require(internal["p"]["bits"] == ports["result"] and set(ports["result"]) <= flops.keys(),
            "unregistered result")
    return sizes


def synth(work, op, strategy, exe, model):
    work.mkdir()
    mode = MODES[op]
    (work/"Product.xum").write_text(SOURCE.read_text().replace("umul(", op+"("))
    shutil.copyfile(HERE/"map.v", work/"map.v")
    cmd = [exe, "Product.xum"]
    info = json.loads(run(work, *cmd, "--emit", "timing"))
    clk, = info["clocks"]
    require(clk["port"] == "clk" and clk["frequency_hz"] == "50000000" and
            not info["unconstrained_clocks"] and not info["exceptions"] and not info["io_budgets"]
            and info["unconstrained_io"] == ["rst", "a", "b", "result"], "clock or IO changes")
    if strategy == "mapped":
        interpreter(work, cmd, mode)
    (work/"dut.il").write_text(run(work, *cmd, "--emit", "rtlil"))
    run(work, "yosys", "-q", "-p", script(op, strategy))
    net = json.loads((work/"net.json").read_bytes())["modules"]["Product"]
    cells = registers(net)
    vectors = mapped(work, model, mode)
    return dict(cells=cells, rtlil=digest(work/"dut.il"), mapped_v=digest(work/"net.v"),
                script=script(op, strategy), samples=COUNT, vectors=vectors,
                interpreter_samples=COUNT if strategy == "mapped" else 0)


def route(root, share, plan):
    op, stage, seed = plan
    strategy = stage if stage in ("baseline", "abc", "builtin") else "mapped"
    work = root/f"{op}-{stage}-{seed}"
    work.mkdir()
    shutil.copyfile(root/f"{op}-{strategy}"/"net.json", work/"net.json")
    prefix = []
    if "XUMI_ICE_ROOT" in os.environ:
        prefix = ["bwrap", "--ro-bind", "/", "/", "--bind", work, work, "--ro-bind", share, "/usr/share"]
    cmd = [*prefix, "nextpnr-ice40", "--up5k", "--package", "sg48", "--seed", str(seed), "--freq", "50",
           "--json", "net.json", "--asc", "test.asc", "--report", "report.json",
           "--detailed-timing-report", "--write", "routed.json"]
    if stage == "builtin":
        cmd.extend(["--placer-heap-timingweight", "100", "--placer-heap-critexp", "5", "--opt-timing"])
    if stage in ("free", "fixed"):
        cmd.extend(["--placer", "sa", "--starttemp", str(TEMPERATURE[op])])
    if stage == "fixed":
        shutil.copyfile(root/f"{op}-free-41"/"sites.json", work/"sites.json")
        shutil.copyfile(HERE/"place.py", work/"place.py")
        cmd.extend(["--pre-place", "place.py"])
    strict = stage == "fixed" or (stage == "free" and seed == 41)
    # Diagnostic runs collect violations. Seed 41 and every floorplan reuse
    # must also pass the tool's own timing check without any exception.
    run(work, *cmd, *([] if strict else ["--timing-allow-fail"]), timeout=90)
    report = evidence(work)
    stats = timing(report, 32, {})
    routed = json.loads((work/"routed.json").read_bytes())["modules"]["top"]["cells"]
    sites = {n: c["attributes"]["NEXTPNR_BEL"] for n, c in routed.items() if c["type"] == "ICESTORM_LC"}
    if stage == "free" and seed == 41:
        (work/"sites.json").write_text(json.dumps(sites, sort_keys=True))
    report["logic_sites"] = sites
    used = {k: v["used"] for k, v in report["utilization"].items() if v["used"]}
    run(work, "yosys", "-qp", "read_json routed.json; rename top Product; write_verilog -noattr routed.v")
    row = dict(timing=stats, strict=strict, used=used, asc=digest(work/"test.asc"), packed_v=digest(work/"routed.v"))
    return row, report


def environment(exe):
    share = Path(os.environ.get("XUMI_ICE_ROOT", "/usr")).resolve()/"share"
    model = Path(shutil.which("yosys")).resolve().parents[1]/"share/yosys/ice40/cells_sim.v"
    tools = {k: digest(Path(shutil.which(k))) for k in ("yosys", "yosys-abc", "nextpnr-ice40", "iverilog", "vvp")}
    tools.update(chipdb=digest(share/"nextpnr/ice40/chipdb-5k.bin"), model=digest(model))
    known = json.loads(BASE.read_bytes())["tools"]
    require(all(known[k] == value for k, value in tools.items()), "unverified tool, database or model")
    tools["xumi"] = digest(exe)
    return share, model, tools


def run_all(exe, jobs):
    share, model, tools = environment(exe)
    mapped_rows, rows, reports, circuits = {}, {}, {}, {}
    with TemporaryDirectory() as tmp, ThreadPoolExecutor(jobs) as pool:
        root = Path(tmp)
        cases = [(op, s) for op in MODES for s in ("baseline", "abc", "builtin", "mapped")]
        tasks = {f"{op}/{s}": pool.submit(synth, root/f"{op}-{s}", op, s, exe, model) for op, s in cases}
        for name, task in tasks.items():
            mapped_rows[name] = task.result()
            print(name, mapped_rows[name]["cells"], flush=True)
        first = [(op, "free", 41) for op in MODES]
        others = [(op, s, 41) for op, s in cases]
        others += [(op, s, seed) for op in MODES for s in ("free", "fixed") for seed in SEEDS
                   if (op, s, seed) not in first]
        for group in (first, others):
            results = pool.map(lambda p: route(root, share, p), group)
            for (op, stage, seed), (row, report) in zip(group, results):
                key = f"{op}/{stage}/{seed}"
                rows[key], reports[key] = row, report
                circuits.setdefault(row["packed_v"], (root/f"{op}-{stage}-{seed}", op))
                print(key, row["timing"]["achieved_mhz"], row["timing"]["status"], flush=True)
        sims = {h: pool.submit(packed, work, model, op) for h, (work, op) in circuits.items()}
        verified = {h: task.result() for h, task in sims.items()}
        print(len(verified), "distinct packed Verilog files", flush=True)
    return dict(packed=verified, tools=tools, device="UP5K-SG48", target_mhz=50, latency=1,
                temperatures=TEMPERATURE, mappings=mapped_rows, routes=rows), reports
