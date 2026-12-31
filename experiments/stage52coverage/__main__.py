"""Rebuild four mapped designs and audit their actual model and path coverage."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path

from xumi_tools.coverage import assess, contract, require

from ..stage7d.measure import digest
from ..stage39b.flow import pinout, replay
from ..stage39b.shared import prepare
from ..stage42paths.flow import prepare_tools
from ..stage46h.device import vectors
from ..syntax.verify_rtl import run
from .checks import faults, verify

HERE = Path(__file__).resolve().parent
PRODUCT = HERE.parent / "stage51timing"
ROUTE = ["--json", "mapped.json", "--write", "routed.json", "--report", "report.json"]


def product(work, compiler, cmd, model, dsp):
    (work/"Product.xum").write_bytes((PRODUCT/"Product.xum").read_bytes())
    clock, = json.loads(run(work, compiler, "Product.xum", "--emit", "timing"))["clocks"]
    require(clock["port"] == "clk" and clock["frequency_hz"] == "50000000", "clock mismatch")
    (work/"dut.il").write_text(run(work, compiler, "Product.xum", "--emit", "rtlil"))
    option = "-dsp" if dsp else ""
    run(work, "yosys", "-qp", "read_rtlil dut.il; synth_ice40 -device u -top Product "+option+
        "; check -assert; scc -expect 0; write_json mapped.json; write_verilog -noattr mapped.v")
    (work/"expected.hex").write_text(vectors(False))
    run(work, "iverilog", "-g2012", "-DNO_ICE40_DEFAULT_ASSIGNMENTS", "-s", "bench",
        "-o", "sim", model, PRODUCT/"bench.sv", "mapped.v")
    require(run(work, "vvp", "sim", timeout=60).strip() == "PASS 65536", "incomplete product replay")
    prefix = cmd[:cmd.index("nextpnr-ice40")]
    run(work, *prefix, "nextpnr-ice40", "--up5k", "--package", "sg48", "--seed", "41",
        "--freq", "50", "--timing-allow-fail", "--detailed-timing-report", "--asc", "pins.asc", *ROUTE)
    return dict(pairs=65536, expected=digest(work/"expected.hex"), source=digest(work/"Product.xum"),
                bench=digest(PRODUCT/"bench.sv"))


def ram(work, compiler, cmd, model, blackbox, cells):
    prepare(work, 256, True)
    run(work, compiler, "Ram.xum", "--image", "DATA=data.hex", "--emit", "sv", "-o", "ram.sv")
    target = "synth_ecp5" if blackbox else "synth_ice40 -device hx"
    run(work, "yosys", "-qp", f"read_verilog -sv ram.sv; {target} -top Ram -json mapped.json; "
        "check -assert; write_verilog -noattr mapped.v")
    if blackbox:
        run(work, *cmd, *ROUTE)
        return dict(status="not_run")
    pinout(work, 256)
    run(work, *cmd, "--detailed-timing-report", "--pcf", "pins.pcf", "--asc", "pins.asc", *ROUTE)
    observed = replay(work, "mapped", 256, model, Counter(cells))
    return dict(observed, source=digest(work/"Ram.xum"), bench=digest(work/"bench.sv"),
                stimulus=digest(work/"stimulus.txt"), image=digest(work/"data.hex"))


def build(work, compiler, cmd, model):
    name = work.name
    work.mkdir()
    contract_path = HERE/(name+".toml")
    plan = contract(contract_path.read_bytes())
    for file, expected in plan["model"]["files"].items():
        require(digest(model.parent/file) == expected, "unverified model")
    if name in ("soft", "dsp"):
        evidence = product(work, compiler, cmd, model, name == "dsp")
    else:
        evidence = ram(work, compiler, cmd, model, name == "blackbox", plan["cells"])
    files = dict(netlist=work/"mapped.json", routed=work/"routed.json", report=work/"report.json")
    receipt = work/"receipt.json"
    hashes = {k: digest(v) for k, v in dict(files, contract=contract_path).items()}
    receipt.write_text(json.dumps(hashes, indent=2, sort_keys=True)+"\n")
    result = assess(contract_path=contract_path, model_root=model.parent, receipt=receipt,
                    elaborate=True, **files)
    return dict(coverage=result, mapped_replay=evidence)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, required=True)
    cli.add_argument("--out", type=Path, required=True, help="new directory for the raw artifacts")
    cli.add_argument("--compare", action="store_true")
    args = cli.parse_args()
    compiler = args.compiler.resolve(strict=True)
    base = args.out.resolve()
    base.mkdir(parents=True)
    ice, ecp, tools = prepare_tools(base)
    share = Path(os.environ.get("XUMI_ICE_ROOT", "/usr")).resolve()/"share"
    tools.update(xumi=digest(compiler), up5k_chipdb=digest(share/"nextpnr/ice40/chipdb-5k.bin"))
    plans = dict(soft=ice, dsp=ice, ram=ice, blackbox=ecp)
    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs = {k: pool.submit(build, base/k, compiler, *v) for k, v in plans.items()}
        cases = {k: job.result() for k, job in jobs.items()}
    result = dict(cases=cases, tools=tools, faults=faults(base, ice[1].parent))
    verify(result)
    (base/"results.json").write_text(json.dumps(result, indent=2, sort_keys=True)+"\n")
    if args.compare:
        expected = json.loads((HERE/"results.json").read_bytes())
        expected["tools"]["xumi"] = tools["xumi"]
        require(expected == result, "coverage archive changed")
    for name, row in cases.items():
        status = row["coverage"]
        print(name, status["model"]["status"], status["timing"]["status"])


if __name__ == "__main__":
    main()
