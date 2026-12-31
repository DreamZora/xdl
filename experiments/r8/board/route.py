"""Build the selected design under a fresh, local FPGA target configuration."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
from shutil import which
import subprocess

from ...project_manifest.__main__ import command_for, invoke, snapshot
from ...project_manifest.targets import resolve
from ...stage11.flow import MANIFEST
from ...stage7d.measure import digest as file_hash, version
from .. import generate

HERE = Path(__file__).resolve().parent
BOARD = MANIFEST.parent.parent / "r8/board"
CASES = {"uart": "uart.toml", "mcu": "target.toml"}


def inputs(work, case):
    target = resolve(BOARD/CASES[case])
    lpf = target.toolchain.files["lpf"]
    (work/lpf.name).write_bytes(lpf.read_bytes())
    if case == "mcu":
        args = generate.materialize(work, "handoff", 25, False)
        project = json.loads((work/"project.json").read_bytes())
        project["probe"] = {k: file_hash(HERE/k) for k in ("pins.sv", "pad.sv")}
        for path in (target.primitive.files["wrapper"], target.toolchain.files["timing"]):
            (work/path.name).write_bytes(path.read_bytes())
        command = args + ["--timing", "board.xdlt"]
    else:
        # Preserve source labels in the SV comments, too. Only the target changes.
        root, project = snapshot(MANIFEST, work/"source")
        del project["target"]
        project["digests"] = {k: project["digests"][k] for k in ("hardware", "timing", "tests")}
        command = command_for(None, project)[1:]
        work = root
        (work/lpf.name).write_bytes(lpf.read_bytes())
    return work, command, dict(case=case, project=project, target=target.lock())


def setup(work, target):
    d, p, t = [target["packages"][target["selected"][k]]["config"]
               for k in ("device", "primitive", "toolchain")]
    if [d["part"], d["speed"], d["package"], p["mapping"], t["seed"], t["placer"], t["router"]] != [
            "85k", "6", "CABGA381", "synth_ecp5", 41, "heap", "router1"]:
        raise ValueError("unknown board package")
    root = Path(os.environ.get("XUMI_ECP_ROOT", "/usr")).resolve(strict=True)
    runner = [] if root == Path("/usr") else [
        "bwrap", "--ro-bind", "/", "/", "--bind", work, work,
        "--ro-bind", root/"share", "/usr/share"]
    model = Path(which("yosys")).resolve().parents[1]/"share/yosys"/p["simulation"]
    if (file_hash(root/"share/nextpnr"/d["chipdb"]) != d["chipdb_sha256"]
            or file_hash(model) != p["simulation_sha256"]):
        raise ValueError("wrong database or simulation cells")
    y, n = version("yosys", "-V"), version("nextpnr-ecp5", "--version")
    if not y.startswith(f"Yosys {t['yosys']} ") or not n.endswith(f"(Version {t['nextpnr']})"):
        raise ValueError("wrong tool version")
    ids = dict(yosys=y, nextpnr=n, iverilog=version("iverilog", "-V"),
               programs={k: file_hash(Path(which(k))) for k in
                         ("yosys", "yosys-abc", "nextpnr-ecp5", "iverilog", "vvp")})
    command = ["nextpnr-ecp5", "--"+d["part"], "--package", d["package"], "--speed", d["speed"],
               "--seed", str(t["seed"]), "--router", t["router"], "--placer", t["placer"]]
    return model, runner, command, ids


def simulate(work, model):
    out = {}
    for name, top, source in (("bidir", "probe", HERE/"pad.sv"), ("firmware", "tb", "design.sv")):
        invoke(work, ["iverilog", "-g2012", "-s", top, "-I", model.parent, "-o", name,
                      "board.sv", HERE/"pins.sv", source, model])
        out[name] = invoke(work, ["vvp", name]).decode().splitlines()[0]
    if out["bidir"] != "BIDIR 7" or not re.fullmatch(r"R8 52380a \d+ 1 [1-9]\d*", out["firmware"]):
        raise ValueError("pin probe failed")
    return out


def compile_xumi(work, args, compiler, case):
    command = [compiler, *args]
    sv = "design.sv" if case == "mcu" else "uart.sv"
    for kind, file in (("sv", sv), ("map", "map.json"), ("timing", "timing.json")):
        (work/file).write_bytes(invoke(work, command, "--emit", kind))
    invoke(work, command, "--verify-map", "map.json", "--verify-sv", sv)
    mapping = json.loads((work/"map.json").read_bytes())
    if (mapping["timing"] != json.loads((work/"timing.json").read_bytes())
            or mapping["outputs"]["sv"]["sha256"] != file_hash(work/sv)):
        raise ValueError("Xumi timing or RTL and map differ")
    return mapping


def simulate_mapped(work, model):
    """Read back the exact ECP5 netlist used for placement."""
    cmd = ["yosys", "-qp", "read_json mapped.json; hierarchy -top board; write_verilog -noattr mapped.v"]
    subprocess.run(cmd, cwd=work, timeout=300, check=True)
    cmd = ["iverilog", "-g2012", "-s", "tb", "-I", model.parent, "-o", "mapped.pins",
           "mapped.v", HERE/"pins.sv", model]
    subprocess.run(cmd, cwd=work, timeout=300, check=True)
    result = subprocess.run(["vvp", "mapped.pins"], cwd=work, text=True, capture_output=True,
                            timeout=1200, check=True)
    return result.stdout.splitlines()[0]


def run_tool(work, log, command):
    with (work/log).open("w") as stream:
        job = subprocess.run(command, cwd=work, stdout=stream, stderr=subprocess.STDOUT, timeout=1200)
    lines = (work/log).read_text().splitlines()
    if job.returncode and (log == "yosys.log" or not any("ERROR:" in s for s in lines)
                           or any("ERROR:" in s and "Max frequency" not in s for s in lines)):
        raise ValueError("\n".join(lines[-15:]))
    return dict(exit=job.returncode, warnings=[s for s in lines if s.startswith(("Warning:", "WARNING:"))])


def flow(base, case, compiler, seed=41):
    from .review import collect
    from .trace import attach, trace_synthesis
    work, args, data = inputs(base, case)
    model, runner, pnr, ids = setup(work, data["target"])
    data["tools"] = ids
    ids["compiler"] = file_hash(compiler)
    mapping = compile_xumi(work, args, compiler, case)
    if case == "mcu":
        data["simulation"] = simulate(work, model)
        design, top = "design.sv board.sv", "board"
    else:
        design, top = "uart.sv", "UartTx"
    synth = f"read_verilog -sv {design}; synth_ecp5 -top {top} -json mapped.json; check -assert"
    ids["synth"] = synth
    data["synth"] = run_tool(work, "yosys.log", ["yosys", "-p", synth])
    pnr += ["--lpf", "board.lpf" if case == "mcu" else "uart.lpf", "--json", "mapped.json",
            "--report", "report.json", "--write", "physical.json", "--textcfg", "device.cfg"]
    if seed == 67 and case == "mcu":
        pnr[pnr.index("--seed")+1] = str(seed)
    elif seed != 41:
        raise ValueError("only the registered MCU seed comparison is allowed")
    ids["pnr"] = pnr
    with ThreadPoolExecutor(max_workers=2) as pool:
        if case == "mcu":
            sim = pool.submit(simulate_mapped, work, model)
            trace = pool.submit(trace_synthesis, work)
        data["route"] = run_tool(work, "run.log", runner + pnr)
        if case == "mcu":
            data["simulation"]["mapped"] = sim.result()
        evidence = collect(data, work, mapping)
        if case == "mcu":
            trace.result()
            attach(work, evidence)
    if file_hash(compiler) != ids["compiler"]:
        raise ValueError("compiler changed while building")
    return evidence
