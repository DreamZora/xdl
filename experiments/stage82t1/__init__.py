"""Physical experiment for the sealed Capture tasks on HX1K-TQ144."""
from collections import Counter
import json
import os
from pathlib import Path
import re
import subprocess

from ..stage66route import route
from ..stage66route.audit import mismatches
from ..stage66route.__main__ import portable
from ..stage82capture.check import Audit, BASE, HERE as ORIGINAL, SOURCES, digest, prepare, require

HERE = Path(__file__).resolve().parent
PCF = HERE/"design.pcf"
PERIODS = {"sample_clk": 20, "log_clk": 25}
FAST = dict.fromkeys(PERIODS, 1)
SEEDS = (41, 42, 43)
MODES = ("initial", "modified")


def run(work, *command):
    result = subprocess.run(command, cwd=work, capture_output=True, timeout=60)
    require(result.returncode == 0, (command, result.stderr.decode()[-1500:]))
    return result.stdout.decode()


def build(work, mode, compiler):
    work.mkdir(parents=True, exist_ok=True)
    expected, _ = prepare(work, mode, BASE/mode)
    archive = json.loads((ORIGINAL/f"{mode}.json").read_text())
    require({f: digest(work/f) for f in SOURCES} == archive["mapping"]["sources"], mode)
    audit = Audit(work, compiler)
    text = audit.xdl("v", "--emit", "v")
    (work/"dut.v").write_text(text)
    require(digest(work/"dut.v") == archive["mapping"]["outputs"]["v"]["sha256"], "changed Verilog")
    (work/"map").mkdir()
    run(work, "yosys", "-ql", "synth.log", "-p",
        "read_verilog dut.v; synth_ice40 -top Capture -json map/mapped.json; check -assert")
    return expected


def fixture():
    db = Path(os.environ["XDL_ICE_ROOT"])/"share/fpga-icestorm/chipdb/chipdb-1k.txt"
    require(digest(db) == "45fc87943a5dbf5ef1f0d7e38ccb30214a9946073367cfb39eb7e547a2aaf073", "chipdb")
    lines = db.read_text().split(".pins tq144\n", 1)[1].split("\n\n", 1)[0]
    bel = {pin: f"X{x}/Y{y}/io{i}" for pin, x, y, i in map(str.split, lines.splitlines())}
    pins = re.findall(r"^set_io (\S+) (\d+)$", PCF.read_text(), re.M)
    require(len(set(dict(pins).values())) == len(pins) == 48, "duplicate or missing pads")
    return {name: bel[pin] for name, pin in pins}


def place(work, seed, fast=False):
    periods = FAST if fast else PERIODS
    name = "fast" if fast else f"seed{seed}"
    return route(work, name, seed, periods, PCF.read_text(), int(fast))


def inspect(out, fast):
    top = json.loads((out/"routed.json").read_text())["modules"]["top"]
    report = json.loads((out/"report.json").read_text())
    log = (out/"route.log").read_text()
    settings = top["settings"]
    require(settings["arch.type"] == "hx1k" and settings["arch.package"] == "tq144"
            and all(int(settings[k], 2) == 1 for k in ("pack", "place", "route")), "routing")
    require(not mismatches(top, fixture()), "changed pin site")
    cells = top["cells"]
    resources = Counter(c["type"] for c in cells.values())
    require(set(resources) == {"ICESTORM_LC", "SB_IO", "SB_GB"} and resources["SB_IO"] == 48
            and resources == {k: v["used"] for k,v in report["utilization"].items() if v["used"]},
            "unexpected packed resources")
    regs = [v for v in cells.values() if v["type"] == "ICESTORM_LC" and v["parameters"]["DFF_ENABLE"] == "1"]
    periods = FAST if fast else PERIODS
    clocks = {}
    for name, period in periods.items():
        net = name+"$SB_IO_IN_$glb_clk"
        timing = report["fmax"][net]
        clock = top["netnames"][net]["bits"]
        gb = cells["$gbuf_"+net]
        require(gb["connections"]["USER_SIGNAL_TO_GLOBAL_BUFFER"] ==
                cells[name+"$sb_io"]["connections"]["D_IN_0"] and gb["connections"]["GLOBAL_BUFFER_OUTPUT"] == clock,
                name+" buffer")
        domain = [r for r in regs if r["connections"]["CLK"] == clock]
        edge = str(int(name == "log_clk"))
        require(len(domain) == (31 if edge == "1" else 72)
                and all(r["parameters"]["NEG_CLK"] == edge for r in domain), name+" polarity")
        require(timing["constraint"]*period == 1000 and (timing["constraint"] > timing["achieved"]) == fast
                and log.count(f"constraining clock net '{name}' to {1000/period:.2f} MHz") == 1, name+" period")
        clocks[name] = dict(ff=len(domain), target=timing["constraint"], mhz=timing["achieved"])
    require(len(regs) == sum(v["ff"] for v in clocks.values()) and len(report["fmax"]) == 2, "clock count")
    files = {f: digest(out/f) for f in ("design.sdc","design.pcf","design.asc","design.sdf")}
    files.update({f+"@YOSYS": portable(out/f) for f in ("mapped.json","routed.json","report.json")})
    return dict(resources=resources, clocks=clocks, files=files)
