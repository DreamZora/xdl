"""Run both pinned FPGA flows independently, including rejected configurations."""
from collections import Counter
import json
import re

from ..r8.board.route import BOARD, setup
from ..stage11.flow import MANIFEST, resolve, tools
from ..stage33b.__main__ import digest, run
from ..stage33b.audit import declarations
from ..stage39b import flow as ice, paths
from ..stage39ecp import flow as ecp
from ..stage39ecp.audit import timing, DPR, FF
from . import compare, require


def prepare_tools(base):
    target = resolve(MANIFEST)
    cmd, hx_model, hx = tools(base, target)
    hx["model"] = digest(hx_model)
    hx["chipdb"] = target.device.config["chipdb_sha256"]
    cmd += [
        "--seed", "41", "--placer", "heap", "--router", "router1", "--freq", "25"]
    hx["command"] = cmd[cmd.index("nextpnr-ice40"):]
    ecpt = resolve(BOARD/"target.toml")
    ecp_model, runner, route, e = setup(base, ecpt.lock())
    require("(* blackbox *)\nmodule DP16KD(" in ecp_model.read_text(), "inspect updated ECP5 model")
    e["chipdb"] = ecpt.device.config["chipdb_sha256"]
    e["model"] = digest(ecp_model)
    e["command"] = route + ["--out-of-context", "--detailed-timing-report", "--freq", "25"]
    return (cmd, hx_model), (runner+e["command"], ecp_model), dict(hx1k=hx, ecp5=e)


def counts(work, name):
    return Counter(c["type"] for c in ecp.top(work/(name+".json"))["cells"].values())


def chip(work, model, blocks, trace):
    run(work, "icepack", "pins.asc", "ram.bin")
    run(work, "iceunpack", "ram.bin", "decoded.asc")
    run(work, "icepack", "decoded.asc", "check.bin")
    require(digest(work/"ram.bin") == digest(work/"check.bin"), "bitstream round trip")
    raw = run(work, "icebox_vlog", "-D", "-d", "tq144", "-l", "-n", "Chip", "decoded.asc")
    (work/"raw.v").write_text(raw)
    (work/"chip.v").write_text(declarations(raw))
    pins = [line.split()[1:] for line in (work/"pins.pcf").read_text().splitlines()]
    signature = re.findall(r"\b(input|output) pin_(\d+)", raw)
    expected = {p: "output" if n.startswith(("delayed[", "q[")) else "input" for n, p in pins}
    require(len(signature) == len(pins) and {p: d for d, p in signature} == expected, "pin mismatch")
    socket = ", ".join(f".pin_{p}({n})" for n, p in pins)
    bench = (work/"bench.sv").read_text().replace("Ram chip(.*);", f"Chip chip({socket});")
    (work/"socket.sv").write_text(bench)
    compare(ice.simulate(work, "chip", model, blocks), trace, "HX1K decoded")
    return digest(work/"ram.bin")


def hx1k(work, depth, read, trace, route, model):
    ice.pinout(work, depth)
    script = read+"; synth_ice40 -top Ram -device hx -json mapped.json; check -assert; write_verilog -noattr mapped.v"
    run(work, "yosys", "-qp", script, log="synth.err")
    mapped = counts(work, "mapped")
    matched = compare(ice.simulate(work, "mapped", model, mapped), trace, "HX1K mapped")
    ff = sum(v for k, v in mapped.items() if k.startswith("SB_DFF"))
    over = ff > 1280
    run(work, *route, "--pcf", "pins.pcf", "--json", "mapped.json", "--report", "timing.json",
        "--sdf", "delay.sdf", "--write", "routed.json", "--asc", "pins.asc",
        log="route.log", status=255 if over else 0)
    log = (work/"route.log").read_text()
    lc = int(re.search(r"ICESTORM_LC:\s+(\d+)/\s+1280", log)[1])
    blocks = {"SB_RAM40_4K": mapped["SB_RAM40_4K"]} if mapped["SB_RAM40_4K"] else {}
    row = dict(ram=blocks, ff=ff, logic=dict(SB_LUT4=mapped["SB_LUT4"], ICESTORM_LC=lc),
               model="digital", sink_ps=[], trace_sha256=matched, pins_sha256=digest(work/"pins.pcf"))
    if over:
        diagnostic = "no BELs remaining to implement cell type 'ICESTORM_LC'"
        require(lc > 1280 and diagnostic in log and not (work/"pins.asc").exists(), "unexpected failure")
        return dict(row, placement="over_capacity", status="over_capacity", error=diagnostic)
    packed = Counter(c["type"] for c in ecp.top(work/"routed.json", "top")["cells"].values())
    require(lc == packed["ICESTORM_LC"] and mapped["SB_RAM40_4K"] == packed["ICESTORM_RAM"], "packing")
    bits = chip(work, model, blocks, trace)
    measured = paths.report(work)
    return dict(row, placement="routed", status="passed", bitstream_sha256=bits,
                sink_ps=measured["launch_sink_ps"], period_ps=measured["period_ps"])


def ecp5(work, read, trace, route, model):
    results = {}
    for name, option in (("ecp5", ""), ("ecp5_nobram", "-nobram")):
        script = read+f"; synth_ecp5 {option} -top Ram -json {name}.json; check -assert"
        ecp.run(work, "yosys", "-qp", script)
        mapped = counts(work, name)
        ecp.run(work, *route, "--json", name+".json", "--report", name+".timing.json",
                "--write", name+".routed.json", log=name+".route.log")
        info = timing(ecp.top(work/(name+".routed.json"), "top"),
                      json.loads((work/(name+".timing.json")).read_bytes()), mapped)
        ram = {k: mapped[k] for k in (DPR, "DP16KD") if mapped[k]}
        row = dict(ram=ram, ff=mapped[FF], logic=dict(TRELLIS_COMB=info["packed"]["TRELLIS_COMB"]),
                   sink_ps=info["sink_ps"], placement="routed", period_ps=max(info["sink_ps"]))
        if mapped["DP16KD"]:
            require(not option, "unexpected DP16KD with -nobram")
            results[name] = dict(row, status="missing_model", model="blackbox")
            continue
        matched = compare(ecp.simulate(work, name, model, mapped), trace, name)
        results[name] = dict(row, status="passed", model="digital", trace_sha256=matched)
        break
    return results
