"""The reviewed host commands and acceptance conditions for the GateMate reference."""
from pathlib import Path

CASES = {
    "pulse_count": dict(samples=24, pins=7, setup_endpoints=4, flops=4, brams=0),
    "masked_bank": dict(samples=4125, pins=55, setup_endpoints=44, flops=11, brams=1),
}
SEEDS = (1, 7, 41)
VIEWS = ("design", "mapped", "routed", "restored")
PRODUCTION = ("export", "synthesis", "pnr_sta", "image")
PACKAGES = {"yosys": "0.52-2", "yosys-abc": "0.52-2", "iverilog": "12.0-3"}
SOURCES = [
    "gatemate",
    "https://github.com/YosysHQ/nextpnr/tree/4f840b1d7d5fddc0f15aebb8126e65423e70dfd6",
    "https://github.com/YosysHQ/prjpeppercorn/tree/c9fbd13c7d671a41285d2cc176842a601611ea3e",
    "https://github.com/YosysHQ/prjpeppercorn-test-cases/tree/d803f0b5b5578d0452d0db894e43ee31fb01ffa0",
]


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def schedule(cpus):
    require(len(cpus) >= 2 and cpus == sorted(set(cpus)), "CPU affinity")
    for window, cpu in enumerate((cpus[0], cpus[-1])):
        for index in range(7):
            offset = index + window
            for design in (reversed(CASES) if offset % 2 else CASES):
                yield dict(window=window + 1, cpu=cpu, trial=index + 1,
                           design=design, seed=SEEDS[offset % len(SEEDS)])


def inputs(paths, design):
    base = Path(paths["checkout"]) / "experiments/stage181"
    gm = Path(paths["gm"])
    return dict(db=gm / "share/nextpnr/himbaechel/gatemate/chipdb-CCGM1A1.bin",
                model=Path("/usr/share/yosys/gatemate/cells_sim.v"), cpe=gm / "cpesim.v",
                bench=base / f"{design}_tb.v", ccf=base / f"{design}.ccf")


def tools(paths):
    root = Path(paths["gm"]) / "bin"
    return dict(yosys="/usr/bin/yosys", nextpnr=root / "nextpnr-himbaechel",
                gmpack=root / "gmpack", gmunpack=root / "gmunpack",
                gmrestore=paths["helper"], iverilog="/usr/bin/iverilog", vvp="/usr/bin/vvp")


def commands(paths, design, seed):
    """Keep independent checks after image delivery, not inside the P&R interval."""
    files = inputs(paths, design)
    source = files["ccf"].parent
    program = tools(paths)
    image = ["--image", f"DATA={source}/table.hex"] if design == "masked_bank" else []
    steps = {
        "export": [paths["xumi"], source / f"{design}.xum", "--emit", "v", "--map", "-o",
                   "design.v", *image, "--timing", source / f"{design}.xumt"],
        "synthesis": [program["yosys"], "-q", "-s",
                      Path(paths["checkout"]) / "extensions/gatemate/ccgm1a1/synth.ys"],
        "pnr_sta": [program["nextpnr"], "--device", "CCGM1A1", "--chipdb", files["db"],
                    "--json", "mapped.json", "--vopt", f"ccf={files['ccf']}", "--vopt", "out=route.txt",
                    "--router", "router2", "--threads", "1", "--freq", "10", "--seed", str(seed),
                    "--write", "routed.json", "--report", "report.json", "--sdf", "route.sdf",
                    "--detailed-timing-report", "--log", "route.log"],
        "image": [program["gmpack"], "route.txt", "image.bit"],
        "decode": [program["gmunpack"], "image.bit", "unpacked.txt"],
        "repack": [program["gmpack"], "unpacked.txt", "roundtrip.bit"],
        "restore": [program["gmrestore"], "design.v.map.json", "mapped.json", "routed.json",
                    "route.txt", "unpacked.txt", files["ccf"], "routed-view.json", "restored.json"],
    }
    for view in VIEWS:
        models = []
        if view != "design":
            models.append(files["model"])
        if view in ("routed", "restored"):
            models.append(files["cpe"])
            netlist = "routed-view" if view == "routed" else "restored"
            steps[f"convert_{view}"] = [
                program["yosys"], "-qp", f"read_json {netlist}.json; write_verilog -noattr -norename {view}.v"]
        defines = ["-DMAPPED"] if view == "mapped" else []
        steps[f"compile_{view}"] = [program["iverilog"], "-g2012", *defines, "-s", "bench",
                                    "-o", f"{view}.vvp", f"{view}.v", *models, files["bench"]]
        steps[f"replay_{view}"] = [program["vvp"], "-N", f"{view}.vvp"]
    return {key: list(map(str, command)) for key, command in steps.items()}
