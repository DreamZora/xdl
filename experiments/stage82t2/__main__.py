import argparse
import json
from pathlib import Path
from shutil import copyfile
import subprocess

from ..sta_probe.ihp.check import CASES
from ..stage82patch.oracle import replay, ports
from ..stage82patch.check import FILES, command, digest, require, write
from ..stage82patch.check.hardware import rtl_bench
from ..stage10.analyze import TCL
from . import HERE, trace
from .report import archive, identity


def run(work, label, *args):
    proc = subprocess.run(args, cwd=work, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=120)
    log = proc.stdout.decode()
    (work/label).write_text(log)
    require(proc.returncode == 0, (work, label, log[-600:]))
    return log


def validate(work, modified, off):
    inputs, outputs = ports(modified)
    rows, _ = replay(modified, force_old=off)

    def line(p, widths, sep):
        return sep.join(format(p[k], f"0{w}b") for k, w in widths.items())+"\n"

    (work/"drive.txt").write_text("".join(line(dict(p, clk=c), inputs, "")
                                          for p, _, _ in rows for c in (0, 1, 0)))
    expected = "".join(line(p, outputs, " ") for _, a, b in rows for p in (b, a, a))
    name = "compat.txt" if off else "normal.txt"
    require(run(work, name, "vvp", "sim") == expected, "mapped behavior")
    return digest(work/name)


def build(work, exe, phase, library):
    modified = phase == "modified"
    archive = json.loads((HERE.parent/"stage82patch/check/results.json").read_bytes())["phases"][phase]
    for name in FILES:
        copyfile(HERE.parent/"stage82patch"/phase/name, work/name)
        require(digest(work/name) == archive["sources"][name], name)
    run(work, "emit.log", *command(exe), "--emit", "v", "-o", "dut.v")
    source = digest(work/"dut.v")
    require(source == archive["modes"]["normal"]["hardware"]["hashes"]["v"], source)
    copyfile(library, work/"map.lib")
    script = ("read_verilog dut.v; synth -top PatchTop -flatten -noabc; check -assert; scc -expect 0; "
              "dfflibmap -liberty map.lib; abc -exe yosys-abc -liberty map.lib; "
              "clean; rename -enumerate -pattern g%; write_json cells.json; "
              "write_verilog -noattr -simple-lhs mapped.v; design -reset; "
              "read_liberty -ignore_miss_func map.lib; write_json lib.json; write_verilog -noattr cells.v")
    run(work, "map.log", "yosys", "-p", script)
    physical = json.loads((work/"cells.json").read_bytes())["modules"]["PatchTop"]
    library = json.loads((work/"lib.json").read_bytes())["modules"]
    graph = trace(physical, library, modified)
    (work/"bench.v").write_text(rtl_bench(*ports(modified)))
    run(work, "compile.log", "iverilog", "-g2005", "-s", "bench", "-o", "sim", "cells.v", "mapped.v", "bench.v")
    checks = [validate(work, modified, off) for off in ((False, True) if modified else (False,))]
    return graph, dict(source=source, mapped=digest(work/"mapped.v"), trace=checks)


def analyze(work, graph, case, lib, scenario):
    period = 1 if scenario == "tight" else 10
    path = work/f"{case}-{scenario}"
    path.mkdir()
    copyfile(work/"mapped.v", path/"mapped.v")
    copyfile(lib, path/"view.lib")
    lines = [f"create_clock -name clk -period {period} [get_ports {{clk}}]"]
    for side, early, late in (("input", "0.1", "0.2"), ("output", "-0.05", "0.15")):
        for pin in graph[side+"s"]:
            if pin == "wr_ready" and scenario == "missing":
                continue
            for mode, val in [("min", early), ("max", late)]:
                lines.append(f"set_{side}_delay -clock clk -{mode} {val} [get_ports {{{pin}}}]")
    if scenario == "cut":
        lines.append("set_false_path -from [get_ports {rst}] -to [get_ports {wr_ready}]")
    (path/"design.sdc").write_text("\n".join(lines)+"\n")

    def join(names):
        return " ".join("{"+n+"}" for n in names)
    pairs = join(n for pair in graph["pairs"] for n in pair)
    text = TCL.read_text().replace("PipeAdd", "PatchTop").replace("lhs[*] rhs[*]", join(graph["inputs"]))
    text = text.replace("sum[*]", join(graph["outputs"]))
    text = text.replace("check_setup -verbose", "check_setup -verbose\nwrite_sdc -digits 6 -no_timestamp effective.sdc")
    text = ("set library view.lib\nset sdc design.sdc\nset transition 0.05\nset load 0.01\n"
            f"set pairs {{{pairs}}}\n"+text)
    (path/"check.tcl").write_text(text)
    log = run(path, "sta.log", "sta", "-no_init", "-no_splash", "-exit", "check.tcl")
    print(work.name, case, scenario, len(log), flush=True)


def main():
    parser = argparse.ArgumentParser()
    for arg in ("compiler", "libs", "out"):
        parser.add_argument("--"+arg, required=True, type=Path)
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    exe = args.compiler.resolve()
    tools = identity(exe)
    libs = {}
    for key, identity, *_ in CASES:
        lib = args.libs/f"sg13g2_stdcell_{key}.lib"
        require(digest(lib) == identity, key)
        libs[key] = lib
    for phase in ("initial", "modified"):
        work = args.out.resolve()/phase
        work.mkdir(parents=True)
        graph, info = build(work, exe, phase, libs[CASES[1][0]])
        write(work/"graph.json", graph)
        write(work/"design.json", info)
        print(phase, len(graph["pairs"]), flush=True)
        for case, lib in libs.items():
            for scenario in (("base", "tight", "missing", "cut") if case.startswith("typ") else ("base",)):
                analyze(work, graph, case, lib, scenario)
    require(tools == identity(exe), "tools changed during replay")
    archive(args.out, tools, args.compare)


if __name__ == "__main__":
    main()
