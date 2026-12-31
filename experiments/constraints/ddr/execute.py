"""Run both Xumi paths in fresh directories and preserve the raw OpenSTA views."""
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess

from ...stage7a.runner import invoke
from ...stage7d.measure import digest, version
from ...stage10.build import libraries, map_design, prepare
from ...syntax.verify_rtl import run
from .ports import BOARD, SCENES, design, endpoints

HERE = Path(__file__).resolve().parent


def rejection(work, compiler):
    shutil.copyfile(HERE/"duplicate.xumt", work/"duplicate.xumt")
    result = invoke(work, [compiler, "PipeAdd.xum", "--timing", "p10.xumt", "--timing", "ports.xumt",
                           "--timing", "duplicate.xumt", "--emit", "timing"])
    if (result.returncode != 1 or result.stdout or not all(k in result.stderr for k in
            ("E_TIMING_CONFLICT: PipeAdd.lhs", "rising(clk)", "falling(clk)", "duplicate.xumt:2:5"))):
        raise ValueError(f"unexpected dual-edge Timing IR response: {result.stderr}")
    return result.stderr.strip()


def native(folder):
    path = folder/"skew.tcl"
    path.write_text("""read_liberty map.lib
read_verilog mapped.v
link_design PipeAdd
read_sdc both.sdc
puts "NATIVE [llength [info commands set_bus_skew]]"
set_bus_skew 1.0 -from [all_registers -output_pins] -to [get_ports {sum[*]}]
""")
    proc = subprocess.run(["sta", "-no_init", "-no_splash", "-exit", path.name],
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, cwd=folder,
                          timeout=30)
    (folder/"skew.log").write_text(proc.stdout)
    if 'invalid command name "set_bus_skew"' not in proc.stdout or "NATIVE 0" not in proc.stdout:
        raise ValueError(f"check native skew support on this STA version: {proc.stdout}")
    return dict(status="unsupported", exit=proc.returncode, log=proc.stdout.strip())


def execute(root, compiler, libs):
    tools = dict(xumi=digest(compiler), sta=version("sta", "-version"), yosys=version("yosys", "-V"),
                 iverilog=version("iverilog", "-V"), version=version(compiler, "--version"))
    work, target, inputs, metadata = prepare(root/"project", compiler)
    if tools["sta"] != target.toolchain.config["sta_version"]:
        raise ValueError("unexpected OpenSTA version")
    views = libraries(libs, target.device.config)
    corner = target.device.config["map_corner"]
    lib = views[corner]
    report = dict(tools=tools, inputs=inputs, timing_ir=rejection(work, compiler),
                  corner=corner, liberty=digest(lib), board=digest(BOARD), probe=digest(HERE/"probe.tcl"))
    for fmt in ("v", "rtlil"):
        mapping = map_design(work, fmt, lib, metadata, target.primitive.config)
        pins = endpoints(mapping)
        folder = work/fmt
        if digest(folder/"map.lib") != report["liberty"]:
            raise ValueError("mapped against a different library")
        pairlist = " ".join(f"{port} {pin}" for port, pin in pins.items())
        script = (HERE/"probe.tcl").read_text()
        (folder/"mapping.json").write_text(json.dumps(mapping, indent=2, sort_keys=True)+"\n")
        cases = {}
        for scene in SCENES:
            sdc, tcl = folder/(scene+".sdc"), folder/(scene+".tcl")
            sdc.write_text(design(metadata["timing"], scene))
            signature = sha256("|".join([scene, fmt, digest(sdc), digest(folder/"mapped.v"),
                                        digest(folder/"map.lib"), report["probe"], report["board"],
                                        digest(work/"base.netmap")]).encode()).hexdigest()
            tcl.write_text(f"puts {{INPUT {signature}}}\nset scene {scene}\nset pairs {{{pairlist}}}\n" + script)
            log = run(folder, "sta", "-no_init", "-no_splash", "-exit", tcl.name)
            (folder/(scene+".log")).write_text(log)
            if ("Error:" in log or "Warning:" in log or not log.endswith("END 13\n")
                    or not log.startswith(f"INPUT {signature}\n")):
                raise ValueError(f"{fmt}/{scene}: {log[:320]}")
            cases[scene] = {ext: digest(folder/(scene+"."+ext))
                            for ext in ("sdc", "tcl", "effective", "log")}
        if digest(folder/"mapped.v") != mapping["netlist"] or digest(folder/"map.lib") != report["liberty"]:
            raise ValueError("netlist or Liberty changed during analysis")
        report[fmt] = dict(mapping=mapping, native=native(folder), artifacts=cases)
    if digest(compiler) != tools["xumi"]:
        raise ValueError("compiler changed")
    return report
