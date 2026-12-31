"""Exercise the unchanged dual-lane design with a project-selected multiplier."""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from xumi_tools.mapping import profile
from ..stage54bind import EXAMPLE, ICE, LOCAL, ROOT, require, run, simulate
from ..stage54bind.trials import bind, digest

HERE = Path(__file__).resolve().parent
PRODUCT = ICE.parent / "product"


def sweep(work, model):
    run("iverilog", "-g2012", "-DNO_ICE40_DEFAULT_ASSIGNMENTS", "-s", "Sweep", "-o", "sweep",
        model, "mapped.v", HERE / "product.sv", cwd=work)
    trace = run("vvp", "sweep", cwd=work)
    values = trace.splitlines()
    require(len(values) == 65536, "missing product samples")
    for i, value in enumerate(values):
        a, b = divmod(i, 256)
        require(value == f"{a*b:04x}", f"{a} times {b} gave {value}")
    return sha256(trace.encode()).hexdigest()


def hardware(work, model, config, hard):
    cap = config["capabilities"]["product"]
    flags = config["options"] + (cap["options"] if hard else [])
    synth = " ".join([config["synth"], "-top Bank -noabc -noabc9", *flags])
    run("yosys", "-q", "-p", f"read_verilog bound.v; {synth}; check -assert; scc -expect 0; "
        "write_json cells.json; write_verilog -noattr mapped.v", cwd=work)
    net = json.loads((work / "cells.json").read_bytes())["modules"]["Bank"]
    cells = [c for c in net["cells"].values() if c["type"] != "$scopeinfo"]
    counts = Counter(c["type"] for c in cells)
    require(counts["SB_DFFESR"] == 2 and counts[cap["cell"]] == int(hard), counts)
    if hard:
        dsp, = (c for c in cells if c["type"] == cap["cell"])
        pins = dsp["connections"]
        for pin in ("A", "B"):
            expected = net["ports"][pin.lower()]["bits"] + ["0"] * 8
            require(pins[pin] == expected, f"incorrect {pin} bits")
        require(pins[cap["output"]][:16] == net["ports"]["product"]["bits"], "incorrect product")
        require(all(int(dsp["parameters"][key], 2) == 0 for key in cap["sign_parameters"]),
                "expected unsigned full product")
    return dict(cells=counts, controls=simulate(work, "Bank", "mapped.v", model),
                products=sweep(work, model), mapped=digest(work / "mapped.v"))


def exercise(work, compiler, model):
    dirs = [LOCAL, ICE, PRODUCT]
    design = EXAMPLE / "Bank.xum"
    first = bind(compiler, design, work / "first", "ice40", dirs, model=model)
    second = bind(compiler, design, work / "again", "ice40", dirs[::-1], model=model)
    require(first == second, "changing argument order changed the binding")
    config = profile((PRODUCT / "up5k.toml").read_bytes())
    logic = hardware(work / "first", model, config, False)
    dsp = hardware(work / "first", model, config, True)
    require(logic == hardware(work / "again", model, config, False), "switchback failed")
    require(logic["controls"] == dsp["controls"] and logic["products"] == dsp["products"],
            "implementation changed state or latency")
    return dict(lock=first["lock"], model=digest(model), bound=first["sha256"], logic=logic, dsp=dsp,
                products_per_run=65536, edges_per_run=48, timing="not_run")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, required=True)
    cli.add_argument("--model", type=Path, required=True)
    cli.add_argument("--compare", action="store_true")
    args = cli.parse_args()
    with TemporaryDirectory() as folder:
        report = exercise(Path(folder), args.compiler.resolve(), args.model.resolve())
    if args.compare:
        require(report == json.loads((HERE / "combined.json").read_bytes()), "different combined run")
    print(json.dumps(report, indent=2, sort_keys=True))
