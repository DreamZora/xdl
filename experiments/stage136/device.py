"""Use one CT256 pinout, two clock targets and fixed seeds across the migration."""
from collections import Counter
import json
import os
from pathlib import Path

from ..stage36a.audit import elaborated
from ..stage94.check import leaves, run, simulate
from ..stage94.hx8k import MHZ, SEEDS
from ..verified_system.check import INPUT, OUTPUT
from .oracle import ports


def synthesis(work, upgrade, steps):
    run(work, "yosys", "-qp",
        "read_verilog -sv Trial.sv; hierarchy -check -top Trial; synth -top Trial -flatten -noabc; "
        "check -assert; scc -expect 0; select -assert-none t:$_DLATCH*; "
        "write_verilog -noattr net.v; write_json net.json")
    modules = json.loads((work / "net.json").read_text())["modules"]
    actual = {k: (v["direction"], len(v["bits"])) for k, v in modules["Trial"]["ports"].items()}
    expected = {k: (direction, w) for direction, group in zip(("input", "output"), ports(upgrade))
                for k, w in group.items()}
    if actual != expected:
        raise ValueError(actual.items() ^ expected.items())
    simulate(work, "net.v", "Trial", steps)
    cells = leaves(modules, "Trial")
    cells.pop("$scopeinfo", None)
    return dict(cells=cells.total(), flops=sum(n for kind, n in cells.items() if "DFF" in kind))


def pins(work, upgrade):
    def bits(extended):
        for group in ports(extended):
            for k, width in group.items():
                for i in range(width):
                    yield k if width == 1 else f"{k}[{i}]"
    bank = dict(zip(bits(True), INPUT + OUTPUT))
    lines, decode = [], []
    for name in bits(upgrade):
        lines.append(f"set_io {name} {bank[name]}\n")
        # Single-bit vectors avoid duplicate scalar net/reg declarations in icebox_vlog.
        bus = name if "[" in name else name + "[0]"
        decode.append(f"set_io {bus} {bank[name]}\n")
    (work / "board.pcf").write_text("".join(lines))
    (work / "decode.pcf").write_text("".join(decode))
    return len(lines)


def cellsim(work, design, steps, inventory):
    model = Path(os.environ.get("XUMI_ICE_ROOT", "/usr"), "share/yosys/ice40/cells_sim.v").resolve()
    run(work, "iverilog", "-g2005", "-DNO_ICE40_DEFAULT_ASSIGNMENTS", "-s", "testbench",
        "-o", design + ".vvp", design + ".v", model, "tb.sv")
    actual = elaborated(work / (design + ".vvp"))
    if actual != dict(inventory, Trial=1, testbench=1):
        raise ValueError((design, inventory, actual))
    if f"PASS Trial {steps}" not in run(work, "vvp", design + ".vvp"):
        raise ValueError(f"{design}: incomplete cell replay")


def setup(report):
    clocks = {}
    for path in report["critical_paths"]:
        if path["from"] != path["to"] or not path["from"].startswith("posedge "):
            continue
        name = path["from"].split()[1]
        clock = report["fmax"][name]
        ns = sum(arc["delay"] for arc in path["path"])
        if clock["constraint"] != MHZ or abs(ns - 1000 / clock["achieved"]) > .01:
            raise ValueError(f"{name}: delay and clock report disagree")
        clocks[name.split("$")[0]] = round(ns, 3)
    if set(clocks) != {"clk_src", "clk_dst"} or len(report["fmax"]) != 2:
        raise ValueError(f"missing internal timing: {clocks}")
    return clocks


def device(work, upgrade, steps):
    share = Path(os.environ.get("XUMI_ICE_ROOT", "/usr"), "share").resolve()
    launcher = []
    if share != Path("/usr/share"):
        launcher = ["bwrap", "--ro-bind", "/", "/", "--bind", work, work,
                    "--ro-bind", share, "/usr/share"]
    n_pins = pins(work, upgrade)
    run(work, "yosys", "-qp",
        "read_verilog -sv Trial.sv; synth_ice40 -top Trial -device hx -json ice.json; "
        "check -assert; write_verilog -noattr ice.v")
    modules = json.loads((work / "ice.json").read_text())["modules"]
    mapped = leaves(modules, "Trial")
    mapped.pop("$scopeinfo", None)
    # SpinalHDL keeps BufferCC hierarchy. Count those scopes as well as each leaf.
    scopes = mapped.copy()
    stack = ["Trial"]
    while stack:
        for cell in modules[stack.pop()]["cells"].values():
            kind = cell["type"]
            if kind in modules and "blackbox" not in modules[kind]["attributes"]:
                stack.append(kind)
                scopes[kind] += 1
    cellsim(work, "ice", steps, scopes)
    timing = {}
    for seed in SEEDS:
        detail = ["--write", "placed.json", "--asc", "pins.asc"] if seed == 41 else []
        report = f"route-{seed}.json"
        run(work, *launcher, "nextpnr-ice40", "--hx8k", "--package", "ct256",
            "--placer", "sa", "--pcf", "board.pcf", "--threads", "1", "--seed", str(seed), "--freq", str(MHZ),
            "--json", "ice.json", "--timing-allow-fail", "--report", report, *detail)
        data = json.loads((work / report).read_text())
        timing[seed] = setup(data)
    placed = json.loads((work / "placed.json").read_text())["modules"]["top"]["cells"]
    physical = Counter(cell["type"] for cell in placed.values())
    if physical["SB_IO"] != n_pins:
        raise ValueError(physical)
    run(work, "yosys", "-qp", "read_json placed.json; rename top Trial; write_verilog -noattr placed.v")
    cellsim(work, "placed", steps, physical)
    run(work, "icepack", "pins.asc", "chip.bin")
    run(work, "iceunpack", "chip.bin", "chip.asc")
    chip = run(work, "icebox_vlog", "-D", "-d", "ct256", "-c", "-p", "decode.pcf",
               "-n", "Trial", "chip.asc")
    (work / "chip.v").write_text(chip)
    cellsim(work, "chip", steps, {})
    return dict(mapped=mapped, placed=physical, setup_ns=timing, bitstream_steps=steps)
