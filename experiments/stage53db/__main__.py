"""Compare stock nextpnr, a fixed-route timing replay, and a fresh patched implementation."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
import os
from pathlib import Path
import shutil
import subprocess

from xumi_tools.coverage import require
from ..stage7d.measure import digest
from ..stage46h.device import vectors
from ..syntax.verify_rtl import run
from .audit import parse_sdf, verify
from .library import CHIP, ICE, NEXT, TIMING, parameters, pinned, read, width


HERE = Path(__file__).resolve().parent
PRODUCT = HERE.parent/"stage51timing"
MODEL = "b5b2bcd86c0d6eea269015aaebff1d5fb66e7ec3f7eded0bde07406e5ac99527"
FLAGS = ("--up5k --package sg48 --seed 41 --freq 50 --timing-allow-fail --detailed-timing-report "
         "--asc test.asc --report report.json --write routed.json --sdf timing.sdf").split()


def mapped(work, compiler, signed):
    work.mkdir()
    source = (PRODUCT/"Product.xum").read_text()
    (work/"Product.xum").write_text(source.replace("umul(", "smul(") if signed else source)
    (work/"dut.il").write_text(run(work, compiler, "Product.xum", "--emit", "rtlil"))
    run(work, "yosys", "-qp", "read_rtlil dut.il; synth_ice40 -device u -top Product -dsp; "
        "check -assert; write_json original.json")
    return json.loads((work/"original.json").read_bytes())


def dsp_cell(top):
    cell, = [c for c in top["cells"].values() if c["type"] == "SB_MAC16"]
    return cell


def modify(template, params):
    net = deepcopy(template)
    top = net["modules"]["Product"]
    cell = dsp_cell(top)
    for field, value in params.items():
        if int(cell["parameters"][field], 2) != value:
            cell["parameters"][field] = format(value, f"0{width(field)}b")
    if params["MODE_8x8"]:
        for port in ("A","B"):
            cell["connections"][port][8:] = ["0"]*8
    if params["A_REG"]:
        for k in ("CE","CLK","AHOLD","BHOLD","IRSTTOP","IRSTBOT","ORSTTOP","ORSTBOT"):
            cell["connections"][k] = top["ports"]["clk"]["bits"] if k == "CLK" else ["1" if k == "CE" else "0"]
            cell["port_directions"][k] = "input"
    return net


def simulate(work, signed, model, stages):
    bench = (PRODUCT/"bench.sv").read_text()
    bench = bench.replace("        tick;\n        if (result", f"        repeat ({stages+1}) tick;\n        if (result")
    bench = bench.replace("i<=65536", f"i<={65536+stages}").replace(
        "(i ? expected[i-1]", f"(i>{stages} ? expected[i-{stages+1}]")
    (work/"bench.sv").write_text(bench)
    (work/"expected.hex").write_text(vectors(signed))
    run(work, "yosys", "-qp", "read_json net.json; check -assert; write_verilog -noattr mapped.v")
    run(work, "iverilog", "-g2012", "-s", "bench", "-o", "sim", model, "bench.sv", "mapped.v")
    require(run(work,"vvp","sim",timeout=60).strip() == "PASS 65536", "incomplete product replay")


def exercise(work, template, code, data, model, stock, patched):
    work.mkdir()
    cfg = parameters(code)
    net = modify(template, cfg)
    stages = cfg["A_REG"] + cfg["BOT_8x8_MULT_REG"] + cfg["PIPELINE_16x16_MULT_REG2"]
    (work/"net.json").write_text(json.dumps(net))
    simulate(work, bool(cfg["A_SIGNED"]), model, stages)
    for tag, cmd in (("stock", stock), ("replay", [patched]), ("fresh", [patched])):
        dst = work/tag
        dst.mkdir()
        source = (["--no-place", "--no-pack", "--json", "../stock/routed.json"] if tag == "replay"
                  else ["--json", "../net.json"])
        log = run(dst, *cmd, *FLAGS, *source, timeout=90)
        (dst/"route.log").write_text(log)
        require(("UP5K DSP boundary timing only" in log) == bool(stages and tag != "stock"),
                "incorrect register boundary warning")
    baseline = json.loads((work/"stock/report.json").read_bytes())
    stock_sdf = parse_sdf(work/"stock/timing.sdf")
    fixed_sdf = parse_sdf(work/"replay/timing.sdf")
    require(stock_sdf[0] == fixed_sdf[0] and digest(work/"stock/test.asc") == digest(work/"replay/test.asc"),
            "replay changed routes")
    if stages == 0:
        require(not baseline["fmax"], "stock timing changed")
    else:
        require(baseline["fmax"] and any(path.endswith("_DSP") and value == 100
                for (path,a,b),value in stock_sdf[1].items() if a == "CLK"), "stock fallback changed")
    result = dict(added_stages=stages, vectors=65536, stock="fallback" if stages else "uncovered",
                  untouched=template==net, asc=digest(work/"stock/test.asc"), fixed_interconnect=True,
                  new_asc=digest(work/"fresh/test.asc"), bench=digest(work/"bench.sv"),
                  expected=digest(work/"expected.hex"))
    if template == net:
        key = "smul" if cfg["A_SIGNED"] else "umul"
        archive = json.loads((PRODUCT/"results.json").read_bytes())
        prior = archive["cases"][f"{key}/rtlil/dsp"]["hashes"]
        require(result["asc"] == prior["test.asc"], "different routing from stage 51")
    for tag in ("replay", "fresh"):
        result[tag] = verify(work/tag,data,cfg)
    return result


def reject(work, patched, original):
    work.mkdir()
    failures = {}
    for name, key, val, reason in [
        ("mixed", "A_SIGNED", "1", "unsupported UP5K DSP mode"),
        ("falling", "NEG_TRIGGER", "1", "unsupported UP5K DSP mode"),
        ("unknown", "A_REG", "x", "invalid UP5K DSP parameter"),
        ("device", "A_REG", "0", "DSP extension requires UP5K"),
        ("clock", "A_REG", "1", "registered UP5K DSP requires CLK"),
    ]:
        design = deepcopy(original)
        params = dsp_cell(design["modules"]["Product"])["parameters"]
        params[key] = val
        if name == "clock":
            params["B_REG"] = params["PIPELINE_16x16_MULT_REG2"] = "1"
        (work/"bad.json").write_text(json.dumps(design))
        device = "--up3k" if name == "device" else "--up5k"
        p = subprocess.run([patched, device, *FLAGS[1:], "--json", "bad.json"], cwd=work, capture_output=True,
                           text=True, timeout=60)
        require(p.returncode > 0 and reason in p.stderr, "incorrect failure: "+name)
        failures[name] = reason
    return failures


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("compiler","icestorm","patched","out"):
        cli.add_argument("--"+name, type=Path, required=True)
    cli.add_argument("--compare", action="store_true")
    args = cli.parse_args()
    base = args.out.resolve()
    base.mkdir(parents=True)
    patched = args.patched.resolve(strict=True)
    codes, library = read(args.icestorm)
    share = Path(os.environ.get("XUMI_ICE_ROOT","/usr")).resolve()/"share"
    model = share/"yosys/ice40/cells_sim.v"
    pinned(model, MODEL)
    pinned(share/"nextpnr/ice40/chipdb-5k.bin", CHIP)
    pinned(share/"fpga-icestorm/chipdb/timings_up5k.txt", TIMING)
    stock = ["nextpnr-ice40"]
    if "XUMI_ICE_ROOT" in os.environ:
        stock = ["bwrap", "--ro-bind", "/", "/", "--bind", base, base, "--ro-bind", share, "/usr/share", *stock]
    compiler = args.compiler.resolve(strict=True)
    designs = {k: mapped(base/k, compiler, k=="S") for k in "US"}
    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs = {k: pool.submit(exercise, base/k, designs[k.split("_")[3]], v, library[k],
                               model, stock, patched) for k,v in codes.items()}
        cases = {name: job.result() for name,job in jobs.items()}
    tools = {k: digest(Path(shutil.which(k))) for k in ("yosys","nextpnr-ice40","iverilog","vvp")}
    tools.update(compiler=digest(compiler), patched=digest(patched), model=MODEL, chipdb=CHIP,
                 nextpnr_revision=NEXT, icestorm_revision=ICE, timings=TIMING,
                 patch=digest(HERE/"up5k.patch"), generator=digest(HERE/"library.py"))
    result = dict(tools=tools, cases=cases, rejects=reject(base/"reject",patched,designs["U"]))
    (base/"results.json").write_text(json.dumps(result, sort_keys=True, indent=2)+"\n")
    if args.compare:
        prior = json.loads((HERE/"results.json").read_bytes())
        for k in ("patched", "compiler"):
            prior["tools"][k] = tools[k]
        require(result == prior, "archive changed")
    for name,row in cases.items():
        print(name, row["stock"], row["replay"]["period_ps"], row["fresh"]["period_ps"])


if __name__ == "__main__":
    main()
