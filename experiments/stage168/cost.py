"""Rebuild the pre-change design and the candidate with identical clocks, pins and traffic."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path

from experiments.evidence import read_bytes
from experiments.stage13.hardware import logic
from experiments.stage33b.__main__ import run
from experiments.stage78lang import require
from experiments.through172.physical.device import device
from experiments.through172.physical.fixture import Design
from .oracle import suite

HERE = Path(__file__).resolve().parent
BEFORE = "de0d78c869267eec04064fb52dbd501a534ba93e1f83f3e6c5f313912e72b2c5"


def previous(path):
    return read_bytes(BEFORE, Path("experiments/stage168") / path)


def libraries(out, current):
    """Also measure the new scheduler alone, retaining the old serial T mux."""
    old = previous("lib/trial/group_arbiter.xdl").decode()
    index = previous("lib/trial/packet.xdl").replace(b'"group_arbiter.xdl"', b'"group_arbiter.xum"')
    new = current.read_text()
    first = old.index("        let data[0]")
    require(new.count("        if N <= 2 {") == 2, "changed ablation boundaries")
    mux = old[first:old.index("        next locked")]
    before = new[:new.rindex("        if N <= 2 {")]
    update = new[new.index("        next locked"):]
    control = before + mux + "        let payload = data[N]\n" + update
    for name, text in (("old", old), ("prefix_only", control), ("new", new)):
        dest = out / name / "trial"
        dest.mkdir(parents=True)
        (dest / "packet.xum").write_bytes(index)
        (dest / "group_arbiter.xum").write_text(text)


def measure(work, compiler, top, n, width, implementation, std):
    work.mkdir()
    args = []
    source = previous(("plain/" if implementation == "hand" else "") + top + ".xdl")
    if implementation == "standard":
        source = source.replace(b"import trial.packet", b"import std.stream as packet")
        args = ["--library-root", std]
    elif implementation != "hand":
        args = ["--library-root", work.parent.parent / implementation]
    name = top + ".xum"
    (work / name).write_bytes(source)
    run(work, compiler, name, *args, "-P", f"N={n}", "-P", f"W={width}", "--emit", "sv", "-o", "dut.sv")
    ins, outs, rows, counts = suite(top, n, width, "group")
    del ins["clk"]
    design = Design(top, ("clk",), ins, outs, [(r["inputs"], r["expect"], r.get("before")) for r in rows])
    run(work, "yosys", "-qp", f"read_verilog -sv dut.sv; synth -flatten -noabc -top {top}; write_json generic.json")
    cost = logic(json.loads((work / "generic.json").read_bytes())["modules"][top])
    result = device(work, design)
    routes = result["routes"]
    return dict(generic=cost, bare=result["bare"], loader_bits=result["socket"]["loader_bits"],
                cycles=len(rows), saturated=counts["full_delivered"], samples=result["mapped_samples"],
                routes={seed: dict(ns=r["setup"]["clk"]["ns"], lc=r["cells"]["ICESTORM_LC"],
                                   gb=r["cells"]["SB_GB"], decoded=r["decoded_samples"])
                        for seed, r in routes.items()})


def compare(work, runs):
    def worst(item):
        return max(t["ns"] for t in item["routes"].values())

    for name, item in runs.items():
        require(item["saturated"] == 32 and all(r["decoded"] == item["samples"]
                for r in item["routes"].values()), (work.name, name, "throughput or replay"))
        for file in ("drive.txt", "board.pcf", "decode.pcf"):
            require((work / "hand" / file).read_bytes() == (work / name / file).read_bytes(),
                    (work.name, name, file))

    hand = runs["hand"]
    for name in ("new", "standard"):
        other = runs[name]
        if "prefix_only" in runs:
            require(hand["generic"]["flops"] - other["generic"]["flops"] >= 3,
                    (work.name, name, "lost the three-bit state saving"))
        require(other["bare"]["SB_LUT4"] <= hand["bare"]["SB_LUT4"]
                and other["generic"]["depth"] <= hand["generic"]["depth"]
                and other["generic"]["flops"] <= hand["generic"]["flops"]
                and worst(other) <= worst(hand), (work.name, name, "hardware regression", other, hand))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("compiler", type=Path)
    cli.add_argument("out", type=Path)
    cli.add_argument("--stdlib", type=Path, required=True)
    cli.add_argument("--jobs", type=int, default=4)
    args = cli.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True)
    compiler = args.compiler.resolve(strict=True)
    std = args.stdlib.resolve(strict=True)
    current = HERE / "lib/trial/group_arbiter.xum"
    require((std / "std/stream/group_arbiter.xum").read_bytes() == current.read_bytes(),
            "standard library differs from the independently checked candidate")
    libraries(out, current)
    report = {}
    jobs = {}
    with ThreadPoolExecutor(args.jobs) as pool:
        for top in ("frame", "writeback"):
            for n, width in ((2, 4), (5, 8)):
                key = f"{top}_{n}"
                work = out / key
                work.mkdir()
                arms = ["hand", "old", "new", "standard"]
                if n == 5:
                    arms.append("prefix_only")
                jobs[key] = {arm: pool.submit(measure, work / arm, compiler, top, n, width, arm, std)
                             for arm in arms}
        for key, tasks in jobs.items():
            runs = {arm: task.result() for arm, task in tasks.items()}
            report[key] = runs
            (out / key / "results.json").write_text(json.dumps(runs, indent=2) + "\n")
    for key, runs in report.items():
        compare(out / key, runs)
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
