"""Place the encoder and recheck the same transfers through routed and decoded hardware."""
import argparse
import json
from pathlib import Path

from experiments.stage33b.__main__ import run
from experiments.stage78lang import require
from experiments.stage94.hx8k import MHZ, SEEDS
from experiments.through172.physical.device import device
from experiments.through172.physical.fixture import Design

from .oracle import workload
from .preflight import ARMS, ROOT, source


def build(work, exe, path, join, flags):
    work.mkdir()
    run(work, exe, path, "-P", "N=5", *flags, "--emit", "sv", "-o", "dut.sv")
    inputs, outputs, rows, _ = workload(5, join=join)
    del inputs["clk"]
    design = Design("encoder", ("clk",), inputs, outputs,
                    [(r["inputs"], r["expect"], r.get("before")) for r in rows])
    report = device(work, design)
    for seed, route in report["routes"].items():
        require(not route["no_registered_path"] and route["setup"]["clk"]["slack_ns"] >= 0,
                (path, seed, route["setup"]))
    return report


def compare(exe, out):
    report = dict(version=run(out, exe, "--version").strip(), device="HX8K-CT256",
                  target_mhz=MHZ, seeds=SEEDS, runs={})
    for join, task in ((False, "original"), (True, "joined")):
        for arm in ARMS:
            case = task + "_" + arm
            flags = ["--library-root", ROOT] if arm == "library" else []
            data = build(out / case, exe, source(arm, join), join, flags)
            report["runs"][case] = data
            print(case, data["mapped_samples"], data["bare"], flush=True)
        for artifact in ("board.pcf", "drive.txt"):
            left, right = [(out / (task + "_" + arm) / artifact).read_bytes() for arm in ARMS]
            require(left == right, (task, artifact))
    (out / "report.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    args.out.mkdir(parents=True)
    compare(args.compiler.resolve(strict=True), args.out.resolve())
