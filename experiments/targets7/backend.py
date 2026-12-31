"""External stages. Every reuse still replays mapped arithmetic and report checks."""
from collections import Counter
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

from ..project_manifest.__main__ import digest
from ..stage7d.measure import digest as sha, version
from ..stage10 import CHECKS
from ..stage10.analyze import TCL, endpoints, readback, summarize
from ..stage10.build import bind, libraries
from ..stage11.audit import NET
from ..stage11.delay import arcs, maximum
from ..syntax.verify_rtl import run
from . import ASIC, CASES, HERE, TYP, fpga

MAP = ("read_verilog design.v; synth -top PipeAdd -flatten -noabc; check -assert; scc -expect 0; "
       "dfflibmap -liberty map.lib; abc -exe yosys-abc -liberty map.lib; "
       "clean; rename -enumerate -pattern g%; write_json mapped.json; "
       "write_verilog -noattr -simple-lhs mapped.v")
ICE = ("read_verilog design.v; synth_ice40 -top PipeAdd -device {} -json mapped.json; "
       "check -assert; write_verilog -noattr mapped.v")


def tools(compiler, libs):
    lib = libraries(libs, ASIC.device.config)
    versions = {k: version(k, flag) for k, flag in [("sta", "-version"), ("yosys", "-V"),
                ("iverilog", "-V"), ("nextpnr-ice40", "--version")]}
    if (not versions["yosys"].startswith("Yosys 0.52 ") or versions["sta"] != "2.0.17"
            or not versions["nextpnr-ice40"].endswith("(Version 0.9-3)")):
        raise ValueError(versions)
    hashes = {k: sha(Path(shutil.which(k))) for k in [*versions, "yosys-abc", "vvp"]}
    devices = {c.part: fpga(c.part) for c in CASES[:3]}
    for name, obj in devices.items():
        cfg, prim = obj.device.config, obj.primitive.config
        if (cfg["part"] != name or cfg["synth"] != {"hx1k": "hx", "lp1k": "lp", "up5k": "u"}[name]
                or cfg["speed"] != name[:2].upper() or prim["mapping"] != "synth_ice40"):
            raise ValueError(f"invalid device {name}")
        model = Path(shutil.which("yosys")).resolve().parents[1]/"share/yosys"/prim["simulation"]
        share = Path(os.environ.get("XUMI_ICE_ROOT", "/usr")).resolve()/"share"
        if (sha(share/"nextpnr"/cfg["chipdb"]) != cfg["chipdb_sha256"]
                or sha(model) != prim["simulation_sha256"]):
            raise ValueError(f"different model or chipdb for {name}")
    locks = {k: v.lock() for k, v in devices.items()}
    return model, lib, dict(versions=versions, tools=dict(hashes, xumi=sha(compiler)),
                            libraries={k: sha(v) for k, v in lib.items()}, asic=ASIC.lock(), fpga=locks)


def synth(work, script, lib=None):
    if lib:
        shutil.copyfile(lib, work/"map.lib")
    run(work, "yosys", "-qp", script)
    return dict(net=(work/"mapped.v").read_text(), data=(work/"mapped.json").read_text())


def verify(work, value, model, flip):
    (work/"mapped.v").write_text(value["net"])
    if model.suffix == ".lib":
        shutil.copyfile(model, work/"map.lib")
        run(work, "yosys", "-qp", "read_liberty -ignore_miss_func map.lib; write_verilog -noattr cells.v")
        model = "cells.v"
    run(work, "iverilog", "-g2012", f"-DFLIP={flip}", "-s", "tb", "-o", "sim",
        str(model), "mapped.v", str(HERE/"mapped.sv"))
    if "checked 256 sums" not in run(work, "vvp", "sim").splitlines():
        raise ValueError("partial mapped simulation")
    top = json.loads(value["data"])["modules"]["PipeAdd"]
    return top, dict(net=digest(value["net"]), bytes=len(value["net"]), sums=256,
                     cells=dict(Counter(c["type"] for c in top["cells"].values())))


def sta(work, lib, net, sdc, aliases, token):
    cfg = ASIC.toolchain.config
    pins = " ".join(f"{{{a}}} {{{b}}}" for a, b in endpoints(aliases))
    script = (f"puts {{INPUT {token}}}\nset transition {cfg['input_transition_ns']}\n"
              f"set load {cfg['output_load_pf']}\nset pairs {{{pins}}}\n"
              "set library timing.lib\nset sdc check.sdc\n" + TCL.read_text())
    shutil.copyfile(lib, work/"timing.lib")
    (work/"mapped.v").write_text(net)
    (work/"check.sdc").write_text(sdc)
    (work/"check.tcl").write_text(script)
    return run(work, "sta", "-no_init", "-no_splash", "-exit", "check.tcl")


def check_sta(log, aliases, period, token):
    slacks, lines, clock = readback(log, token, aliases, period)
    if "Warning:" in log or set(slacks) != set(CHECKS):
        raise ValueError("missing STA checks or warnings")
    return dict(summarize(slacks, lines), clock=clock, pairs=[[*k, slacks[k]] for k in CHECKS],
                paths=digest(log), bytes=len(log))


def pnr(work, device, mapped, period, routed):
    cfg, flow = device.device.config, device.toolchain.config
    (work/"mapped.json").write_text(mapped)
    shutil.copyfile(device.device.files["pcf"], work/"pins.pcf")
    args = ["nextpnr-ice40", "--"+cfg["part"], "--package", cfg["package"], "--json",
            "mapped.json", "--pcf", "pins.pcf", "--placer", flow["placer"], "--router",
            flow["router"], "--seed", str(flow["seed"]), "--freq", str(1000//period),
            "--sdf", "paths.sdf", "--report", "report.json", "--detailed-timing-report",
            "--write", "top.json", *([] if routed else ["--no-route"])]
    if os.environ.get("XUMI_ICE_ROOT"):
        share = Path(os.environ["XUMI_ICE_ROOT"]).resolve()/"share"
        args = ["bwrap", "--ro-bind", "/", "/", "--bind", work, work,
                "--ro-bind", share, "/usr/share", *args]
    p = subprocess.run(args, cwd=work, timeout=60, text=True, stdout=subprocess.PIPE,
                       stderr=subprocess.STDOUT)
    if any("ERROR:" in line and "Max frequency" not in line for line in p.stdout.splitlines()):
        raise ValueError(p.stdout[-1500:])
    clocks = re.findall(r"Max frequency for clock '([^']+)': ([.\d]+) MHz "
                        r"\((PASS|FAIL) at ([.\d]+) MHz\)", p.stdout)
    return dict(exit=p.returncode, clocks=clocks,
                pins=dict(re.findall(r"constrained '([^']+)' to bel '([^']+)'", p.stdout)),
                top=json.loads((work/"top.json").read_text())["modules"]["top"],
                sdf=(work/"paths.sdf").read_text(), report=json.loads((work/"report.json").read_text()))


def check_fpga(run_data, cfg, period, routed):
    top, report, text = (run_data[k] for k in ("top", "report", "sdf"))
    settings, cells = top["settings"], top["cells"]
    if (settings["arch.type"] != cfg["part"] or settings["arch.package"] != cfg["package"]
            or float(settings["target_freq"]) != 1e9/period or int(settings["place"], 2) != 1
            or int(settings.get("route", "0"), 2) != routed):
        raise ValueError("wrong device, frequency or stage")
    placed = {n.removesuffix("$sb_io"): c["attributes"]["NEXTPNR_BEL"]
              for n, c in cells.items() if c["type"] == "SB_IO"}
    ports = {"clk"} | {f"{n}[{i}]" for n in ("lhs", "rhs", "sum") for i in range(5 if n=="sum" else 4)}
    if placed != run_data["pins"] or set(placed) != ports or len(set(placed.values())) != 14:
        raise ValueError(f"different physical pin assignment {placed}")
    actual = Counter(c["type"] for c in cells.values())
    usage = report["utilization"]
    if (set(actual)-usage.keys()
            or any(v["used"] != actual[k] or v["used"] > v["available"] for k, v in usage.items())):
        raise ValueError("physical resource counts")
    for cell in cells.values():
        if cell["parameters"].get("DFF_ENABLE") == "1":
            if (cell["connections"]["CLK"] != top["netnames"][NET]["bits"]
                    or cell["parameters"]["NEG_CLK"] != "0" or cell["parameters"]["ASYNC_SR"] != "0"):
                raise ValueError("unexpected register clock or reset")
    _, launch, sinks = arcs(text)
    preferred = None
    if routed:
        clock = "posedge "+NET
        chain, = [p["path"] for p in report["critical_paths"] if p["from"] == p["to"] == clock]
        sink = chain[-1]["to"]
        preferred = sink["cell"]+"/"+sink["port"]
        observed = {e["cell"]+"/"+e["port"] for net in report["detailed_net_timings"]
                    for e in net["endpoints"]}
        if observed != set(sinks) | {f"sum[{i}]$sb_io/D_OUT_0" for i in range(5)}:
            raise ValueError(f"uncovered physical endpoints {observed ^ set(sinks)}")
    path = maximum(text, cells, preferred)
    if path["registers"] != 13:
        raise ValueError("wrong state count")
    slack = 1000*period - path["delay_ps"]
    if len(run_data["clocks"]) != 1 + routed:
        raise ValueError(f"clock count {run_data['clocks']}")
    name, mhz, status, target = run_data["clocks"][-1]
    if (name != NET or float(target) != 1000/period or (status == "PASS") != (slack >= 0)
            or run_data["exit"] != int(routed and slack < 0)):
        raise ValueError(f"timing verdict {run_data['clocks']} {slack}")
    if routed:
        freq = report["fmax"][NET]
        if freq["constraint"] != 1000/period or abs(freq["achieved"] - 1e6/path["delay_ps"]) > .001:
            raise ValueError("different critical delay")
        kinds = {"clk-to-q": "CLK_Q", "routing": "INTERCONNECT", "logic": "IOPATH", "setup": "SETUP"}
        for step, (pin, kind, ps, _) in zip(chain, path["path"], strict=True):
            dst = step["to"]
            if (pin != dst["cell"]+"/"+dst["port"] or kind != kinds[step["type"]]
                    or abs(1000*step["delay"]-ps) > .001):
                raise ValueError(f"critical path discrepancy {step} {pin}")
    return dict(path, slack_ps=slack, status=status, log_mhz=mhz, launches=sorted(launch),
                checks=sorted(sinks), usage=usage, pins=placed, sdf=digest(text), bytes=len(text))
