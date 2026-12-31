"""Produce independent, inspectable mapping, replay and routing artifacts."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess

from ..r8.board.route import BOARD, resolve, setup
from ..stage7d.measure import digest
from ..stage36a.audit import elaborated
from ..stage39b.shared import check, prepare, require
from . import CASES


def run(work, *args, log=None):
    result = subprocess.run(args, cwd=work, capture_output=True, text=True, timeout=600)
    if log is not None:
        (work/log).write_text(result.stderr)
    if result.returncode or (log is None and result.stderr):
        raise ValueError(f"{work.name} {args[0]}: {result.stderr[-1000:]} {result.stdout[-300:]}")
    return result.stdout


def top(path, module="Ram"):
    return json.loads(path.read_bytes())["modules"][module]


def simulate(work, name, model, counts):
    run(work, "yosys", "-qp", f"read_json {name}.json; hierarchy -top Ram; write_verilog -noattr {name}.v")
    run(work, "iverilog", "-g2012", "-s", "tb", "-I", model.parent,
        "-o", name+".vvp", name+".v", "bench.sv", model)
    require(elaborated(work/(name+".vvp")) == counts, "wrong set of active digital models")
    trace = run(work, "vvp", name+".vvp")
    (work/(name+".trace")).write_text(trace)
    return trace


def build(base, compilers, model, route, depth, variant):
    work = base/f"{depth}-{variant}"
    work.mkdir()
    prepare(work, depth, variant == "manual_sv")
    fmt = variant.split("_")[1]
    compiler = compilers[variant if variant.startswith("forward") else "default"]
    run(work, compiler, "Ram.xum", "--image", "DATA=data.hex",
        "--emit", "sv" if fmt == "sv" else "rtlil", "-o", "ram."+fmt)
    read = "read_verilog -sv ram.sv" if fmt == "sv" else "read_rtlil ram.il"
    for name, option in (("native", ""), ("distributed", "-nobram")):
        script = f"{read}; synth_ecp5 {option} -top Ram -json {name}.json; check -assert"
        run(work, "yosys", "-qp", script)
        counts = Counter(c["type"] for c in top(work/(name+".json"))["cells"].values())
        run(work, *route, "--json", name+".json", "--report", name+".timing.json",
            "--write", name+".routed.json", log=name+".route.log")
        if counts["DP16KD"]:
            require(name == "native", "unexpected black box in distributed configuration")
            continue
        check(simulate(work, name, model, counts), depth)
        break
    print(work.name, name, flush=True)


def generate(base: Path, compilers, jobs):
    base.mkdir(parents=True)
    target = resolve(BOARD/"target.toml").lock()
    model, runner, command, tools = setup(base, target)
    require("(* blackbox *)\nmodule DP16KD(" in model.read_text(), "inspect new block RAM model")
    command += ["--out-of-context", "--detailed-timing-report", "--freq", "25"]
    tools.update(compilers={key: digest(file) for key, file in compilers.items()},
                 model=digest(model), command=command,
                 chipdb=target["packages"][target["selected"]["device"]]["config"]["chipdb_sha256"])
    (base/"tools.json").write_text(json.dumps(tools, indent=2))
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        tasks = [pool.submit(build, base, compilers, model, runner+command, d, v) for d, v in CASES]
        for task in tasks:
            task.result()
    require(tools["compilers"] == {key: digest(file) for key, file in compilers.items()},
            "compiler changed during build")
    return model
