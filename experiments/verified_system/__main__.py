"""Rebuild and verify the original iCE40 HX8K CT256 models. Run from repo root."""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

from .check import (DATABASE, MODEL, cells, coverage, digest, flip, inspect_asc,
                    memory_cells, socket, validate)
from .oracle import CODE, CORE, LIBS, RELEASE_INPUTS, require, sources, stimulus


def run(work, *args, log=None, expect_error=False):
    p = subprocess.run(args, cwd=work, capture_output=True, text=True, timeout=180,
                       env=dict(os.environ, PYTHONHASHSEED="0"))
    if log:
        (work / log).write_text(p.stderr)
    if (p.returncode != 0) != expect_error or p.returncode < 0:
        raise RuntimeError(f"{args} exited {p.returncode}\n{p.stderr[-1400:]}\n{p.stdout[-500:]}")
    return p.stderr if expect_error else p.stdout


def prepare(work, compiler, *, revision=None):
    files = sources(revision)
    for name, data in files.items():
        (work / name).write_bytes(data)
    (work / "socket.pcf").write_text(socket(files["board.pcf"].decode()))
    run(work, "clang", "--target=riscv32-unknown-elf", "-march=rv32i", "-mabi=ilp32",
        "-nostdlib", "-fuse-ld=lld", "-Wl,-Ttext=0x80000000,--no-relax", "-o", "boot.elf", "boot.S")
    run(work, "llvm-objcopy", "-j", ".text", "-O", "binary", "boot.elf", "boot.bin")
    require((work / "boot.bin").read_bytes() == b"".join(x.to_bytes(4, "little") for x in CODE),
            "firmware differs from reference")
    stimulus(work)
    suffix = ".xdl" if revision is not None else ".xum"
    cmd = [compiler, "Board" + suffix, *(opt for f in LIBS for opt in ("--lib", f.stem + suffix)),
           "--image", "BOOT=boot.hex"]
    reply = run(work, *cmd, "--sim", "checks.jsonl")
    require(len(reply.splitlines()) == 313 and json.loads(reply.splitlines()[-1]) ==
            dict(checked=312, engine="interpreter", samples=312, status="ok"), "incomplete Xumi run")
    (work / "simulation.log").write_text(reply)
    run(work, *cmd, "--emit", "v", "-o", "board.v")
    run(work, *cmd, "--emit", "map", "-o", "map.json")
    require(json.loads(run(work, *cmd, "--verify-map", "map.json", "--verify-v", "board.v")) ==
            dict(ok=True, top="Board", verified=["map", "v"]), "map verification failed")
    return {name: digest(work / name) for name in files}


def route(work, share, carry):
    launcher = []
    if share != Path("/usr/share"):
        launcher = ["bwrap", "--ro-bind", "/", "/", "--bind", work, work, "--ro-bind", share, "/usr/share"]
    opts = "" if carry else "-nocarry"
    run(work, "yosys", "-qp", f"read_verilog board.v; synth_ice40 -top Board -device hx {opts} "
        "-json mapped.json; check -assert; write_verilog -noattr mapped.v", log="synth.log")
    run(work, *launcher, "nextpnr-ice40", "--hx8k", "--package", "ct256", "--pcf", "board.pcf",
        "--json", "mapped.json", "--seed", "41", "--placer", "heap", "--router", "router1",
        "--freq", "25", "--report", "timing.json", "--write", "routed.json", "--asc", "pins.asc",
        log="route.log")
    run(work, "yosys", "-qp", "read_json routed.json; rename top Board; write_verilog -noattr routed.v")
    t = json.loads((work / "timing.json").read_bytes())["fmax"]
    clock, = t.values()
    require(clock["constraint"] == 25 and clock["achieved"] >= 25, "clock setup estimate")
    mapped = cells(work / "mapped.json", "Board")
    routed = cells(work / "routed.json", "top")
    memory_cells(mapped, False)
    sites = memory_cells(routed, True)
    floating = [v["attributes"]["NEXTPNR_BEL"] for v in routed.values()
                if v["type"] == "ICESTORM_LC" and v["connections"]["COUT"]
                and not v["connections"]["CIN"] and v["parameters"]["CIN_CONST"] == "0"]
    m = dict(Counter(v["type"] for v in mapped.values() if v["type"] != "$scopeinfo"))
    r = dict(Counter(v["type"] for v in routed.values()))
    require(r["SB_IO"] == 96 and set(r) == {"SB_IO", "SB_GB", "ICESTORM_LC", "ICESTORM_RAM"},
            "unexpected primitives")
    require(bool(m.get("SB_CARRY")) == carry and (len(floating) == 1 if carry else not floating),
            "unreviewed carry mapping")
    return dict(clock=clock, mapped=m, routed=r, sites=sites, floating_carry=floating)


def replay(work, model, name, counts, *, chip=False, bad=False, diagnostic=False):
    flags = ["-DSOCKET"] if chip else []
    exe = name + ".vvp"
    run(work, "iverilog", "-g2005", "-DNO_ICE40_DEFAULT_ASSIGNMENTS", "-s", "tb",
        *flags, "-o", exe, name + ".v", *([model] if counts else []), "bench.v", log=name+".warnings")
    warnings = (work / (name+".warnings")).read_text().splitlines()
    expected = ([f"output port {n} is coerced to inout." for n in ("status", "payload", "leds", "lanes", "addr")]
                if name == "routed" else [])
    require(sorted(line.split("warning: ")[-1] for line in warnings) == sorted(expected), warnings[:3])
    active = Counter(re.findall(r'\.scope module, "[^"]+" "([^"]+)"', (work / exe).read_text()))
    if not counts:
        counts = {name: 1 for name in (*CORE, "Fabric", "ApbGpio")}
    require(active == {"tb": 1, "Chip" if chip else "Board": 1, **counts}, "primitive coverage")
    text = run(work, "vvp", exe)
    (work / (name+".trace")).write_text(text)
    if diagnostic:
        ref = (work / "board.trace").read_text().splitlines()
        lines = text.splitlines()
        require(len(lines) == len(ref) and lines[:42] == ref[:42] and lines[42].lower() ==
                "22 s 1 0 1 0 0 x 0 4000000x f 3542e79c 0 00", "different carry diagnosis")
        return dict(first=lines[42], expected=ref[42], accepted=False)
    return validate(text, bad)


def decode(work, model, case, asc, sites, carry):
    bad = case == "bad"
    path = work / (case+".asc")
    path.write_text(asc)
    run(work, "icepack", path.name, case+".bin")
    run(work, "iceunpack", case+".bin", case+".readback")
    run(work, "icepack", case+".readback", case+".copy")
    require((work / (case+".bin")).read_bytes() == (work / (case+".copy")).read_bytes(),
            "bitstream round trip")
    text = (work / (case+".readback")).read_text()
    inspect_asc(text, sites, bad)
    decoded = run(work, "icebox_vlog", *([] if carry else ["-D"]), "-d", "ct256", "-c",
                  "-p", "socket.pcf", "-n", "Chip", case+".readback")
    (work / (case+".v")).write_text(decoded)
    if case == "nominal":
        err = run(work, "iverilog", "-g2005", "-s", "Chip", "-tnull", case+".v", expect_error=True)
        require(err.count("Unknown module type: SB_RAM40_4K") == 2, "missing-model control")
    return text, replay(work, model, case, {"SB_RAM40_4K": 2}, chip=True, bad=bad)


def build(work, compiler, carry, *, revision=None):
    work.mkdir(parents=True)
    share = Path(os.environ.get("XUMI_ICE_ROOT", "/usr")).resolve() / "share"
    model = share / "yosys/ice40/cells_sim.v"
    database = share / "nextpnr/ice40/chipdb-8k.bin"
    require(digest(model) == MODEL and digest(database) == DATABASE, "wrong model or chip database")
    identity = dict(sha256=digest(compiler), version=run(work, compiler, "--version").strip())
    files = prepare(work, compiler, revision=revision)
    layout = route(work, share, carry)
    print(layout, flush=True)
    traces = dict(board=replay(work, model, "board", {}),
                  mapped=replay(work, model, "mapped", layout["mapped"]),
                  routed=replay(work, model, "routed", dict(layout["routed"], SB_RAM40_4K=2),
                                diagnostic=carry))
    sites = layout["sites"]
    asc, traces["nominal"] = decode(work, model, "nominal", (work / "pins.asc").read_text(), sites, carry)
    if not carry:
        broken, traces["bad"] = decode(work, model, "bad", flip(asc, sites, False), sites, False)
        restored, traces["restored"] = decode(work, model, "restored", flip(broken, sites, True), sites, False)
        require(asc == restored and digest(work / "nominal.bin") == digest(work / "restored.bin")
                != digest(work / "bad.bin"), "incorrect bitstream recovery")
    require(digest(model) == MODEL and digest(compiler) == identity["sha256"], "substituted file")
    tools = {name: digest(Path(shutil.which(name))) for name in
             ("yosys", "yosys-abc", "nextpnr-ice40", "icepack", "iceunpack", "icebox_vlog",
              "iverilog", "vvp", "clang", "ld.lld", "llvm-objcopy")}
    names = ["board.v", "map.json", "checks.jsonl", "stimulus.txt", "socket.pcf", "boot.bin",
             "boot.hex", "simulation.log", "nominal.bin", "nominal.v", "mapped.v", "routed.v"]
    if not carry:
        names.extend(["bad.bin", "restored.bin"])
    return dict(compiler=identity, target="HX8K-CT256", seed=41, nocarry=not carry,
                model=MODEL, database=DATABASE, tools=tools, sources=files, layout=layout,
                coverage=coverage(), traces=traces, digests={k: digest(work / k) for k in names})


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, required=True)
    cli.add_argument("--work", type=Path, required=True)
    cli.add_argument("--historical", action="store_true",
                     help="use the 1.0.1 input tree instead of working tree sources")
    cli.add_argument("--carry-diagnostic", action="store_true", help="only reproduce the rejected mapping")
    args = cli.parse_args()
    out = args.work.resolve()
    report = build(out, args.compiler.resolve(strict=True), args.carry_diagnostic,
                   revision=RELEASE_INPUTS if args.historical else None)
    (out / "results.json").write_text(json.dumps(report, sort_keys=True, indent=2)+"\n")
    print(report["traces"])
