"""Rebuild the exact 64e word-level map and route it with independent clocks."""
import json
import os
from pathlib import Path
import shutil
import subprocess

from xumi_tools.coverage import decode, require
from xumi_tools.project.manifest import digest
from ..evidence import read_bytes
from ..ram_evidence import RAM_1_0_0
from ..stage52mapping.__main__ import portable_digests
from ..stage64ram.__main__ import BASE, CELLS, DESIGN, DUT, LIBS, TIMING, TOP, host, run

HERE = Path(__file__).resolve().parent
PCF = HERE / "design.pcf"
PACKAGE = Path("extensions/ice40/ram")
PERIODS = {"tx_clk": 10, "rx_clk": 20}
SEEDS = (41, 42, 43)


def mapping_reference():
    return decode(read_bytes(RAM_1_0_0, BASE / "results.json"))["maps"]["rtlil"]["artifacts"]


def sdc(periods):
    return "".join(f"create_clock -period {ns} [get_ports {port}]\n" for port, ns in periods.items())


def prepare(work, compiler):
    """Keep the source, lock, timing intent and full mapping inputs for all trials."""
    work.mkdir(parents=True, exist_ok=True)
    require(not any(work.iterdir()), f"expected empty output directory: {work}")
    for source in (TOP, *LIBS, TIMING):
        dest = work / "sources" / source
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, dest)
    text = run(compiler, *DESIGN, "--timing", TIMING, "--emit", "timing")
    (work / "timing.json").write_text(text)
    doc = json.loads(text)
    clocks = doc["clocks"]
    require(doc["module"] == DUT.top and len(clocks) == 2 and doc["sta"] == "not_run"
            and {c["port"]: int(c["period_ns"]) for c in clocks} == PERIODS
            and all(c["direction"] == "input" and c["default_waveform"] and c["rise_ns"] == "0"
                    and int(c["frequency_hz"]) * PERIODS[c["port"]] == 10**9 for c in clocks),
            "expected 64e primary clocks")
    extension = host(work, PACKAGE, compiler)
    target = work / "map"
    text = run(*extension, "ice40.ram:map", "--", *DESIGN, "--compiler", compiler, "--out", target)
    (work / "map-summary.json").write_text(text)
    mapped = json.loads(text)
    require(mapped["backend"] == "rtlil" and mapped["cells"] == CELLS["rtlil"]
            and mapped["matches"] == {"ram": {"history.0.0": dict(live_bits=16, pin="RDATA")}}
            and mapped["timing"] == "not_run", "wrong memory mapping")
    artifacts = portable_digests(target, mapped)
    require(artifacts == mapping_reference()
            and all(digest(target / name) == value for name, value in mapped["artifacts"].items()),
            "different 64e mapping inputs, IR or netlist")
    return artifacts


def route(work, name, seed, periods=PERIODS, pcf=None, code=0):
    """Perform one real placement and route. A failed clock goal still has a report."""
    out = (work / name).resolve()
    out.mkdir()
    shutil.copyfile(work / "map/mapped.json", out / "mapped.json")
    (out / "design.pcf").write_text(PCF.read_text() if pcf is None else pcf)
    (out / "design.sdc").write_text(sdc(periods))
    cmd = ["nextpnr-ice40", "--hx1k", "--package", "tq144", "--seed", str(seed),
           "--json", "mapped.json", "--pcf", "design.pcf", "--sdc", "design.sdc",
           "--report", "report.json", "--write", "routed.json", "--sdf", "design.sdf",
           "--asc", "design.asc", "--detailed-timing-report"]
    share = Path(os.environ["XUMI_ICE_ROOT"]).resolve() / "share"
    if share != Path("/usr/share"):
        cmd = ["bwrap", "--ro-bind", "/", "/", "--bind", out, out,
               "--ro-bind", share, "/usr/share", *cmd]
    with (out / "route.log").open("wb") as log:
        result = subprocess.run(cmd, cwd=out, stderr=subprocess.STDOUT, stdout=log, timeout=240)
    require(result.returncode == code, (result.returncode, out / "route.log"))
    return out
