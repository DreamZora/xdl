"""Map each Ledger to iCE40 HX and check real cells against the sealed transaction model."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from shutil import which
from tempfile import TemporaryDirectory

from ..rtl_map.audit import require
from ..stage7a.runner import invoke, success, check_ports
from ..stage7d.measure import digest, version
from ..stage33b.audit import coverage
from ..stage36a.audit import elaborated
from ..syntax.check import BENCH_TOP, simulate
from ..syntax.verify_rtl import run
from . import HERE, SEAL, case, sealed
from .__main__ import setup
from .oracle import WIDTHS

PLANS = {
    "library": ("old", "ordinary", "gates"),
    "previous": ("old", "native", "gates"),
    "current": ("compiler", "native", "gates"),
    "word": ("compiler", "native", "rtlil"),
}


def measure(design, plan, paths, ledger):
    build, mode, target = PLANS[plan]
    with TemporaryDirectory(prefix="ledger-hx-") as tmp:
        work = Path(tmp)
        cmd, _, sources = setup(work, design, mode, None)
        text = success(invoke(work, [paths[build], *cmd], "--emit", target))
        (work / "input.il").write_text(text)
        original = digest(work / "input.il")
        require(sources == ledger["files"] and digest(work / "vectors.jsonl") == ledger["vectors"],
                "inputs differ from holdout")
        if plan != "current":
            require(original == ledger["outputs"][target]["sha256"], "original netlist changed")
        run(work, "yosys", "-qp", "read_rtlil input.il; hierarchy -check -top Ledger; "
            "synth_ice40 -device hx -top Ledger; check -assert; scc -expect 0; "
            "write_json mapped.json; write_verilog -noattr mapped.v")
        module = json.loads((work / "mapped.json").read_bytes())["modules"]["Ledger"]
        check_ports(module, design.inputs, design.outputs)
        model = paths["model"].read_text()
        counts = coverage(module["cells"], model)
        require("SB_LUT4" in counts and
                all(name.startswith("SB_DFF") or name in {"SB_LUT4", "SB_CARRY"} for name in counts),
                f"unexpected mapped cells {counts}")
        flops = sum(count for name, count in counts.items() if name.startswith("SB_DFF"))
        require(design.state_bits - int(design.params["A"] == 1) <= flops <= design.state_bits,
                f"unexpected state count {flops}")
        source = "`define NO_ICE40_DEFAULT_ASSIGNMENTS\n" + model + "\n" + (work / "mapped.v").read_text()
        (work / "dut.v").write_text(source)
        simulate(work, design, design.vectors, "v", simulation_timeout=150)
        require(elaborated(work / "sim") == {**counts, "Ledger": 1, BENCH_TOP: 1},
                "primitive coverage mismatch")
        counts.setdefault("SB_CARRY", 0)
        n = len(design.vectors)
        return dict(cells=counts, flops=flops, vectors=ledger["vectors"], cycles=n,
                    observations=2*n-1, netlist=original, mapped=digest(work / "mapped.v"),
                    stimulus=digest(work / "vectors.bin"))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--old", required=True, type=Path)
    cli.add_argument("--compiler", required=True, type=Path)
    cli.add_argument("--model", type=Path)
    cli.add_argument("--jobs", type=int, choices=range(1, 9), default=3)
    cli.add_argument("--compare", action="store_true")
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    sealed()
    archived = json.loads((HERE / "results.json").read_bytes())
    paths = {name: Path(which(name)).resolve(strict=True)
             for name in ("yosys", "yosys-abc", "iverilog", "vvp")}
    paths.update(old=args.old.resolve(strict=True), compiler=args.compiler.resolve(strict=True),
                 model=(args.model or paths["yosys"].parents[1]/"share/yosys/ice40/cells_sim.v")
                 .resolve(strict=True))
    hashes = {k: digest(p) for k, p in paths.items()}

    def check(job):
        design, plan = job
        key = f"{design.key}/{plan}"
        mode = PLANS[plan][1]
        result = measure(design, plan, paths, archived["cases"][f"{design.key}/{mode}/clean"])
        print(key, result["cells"], flush=True)
        return key, result

    with ThreadPoolExecutor(args.jobs) as pool:
        jobs = ((case(a, b), plan) for a, b in reversed(WIDTHS) for plan in PLANS)
        cases = dict(pool.map(check, jobs))
    require(hashes == {k: digest(p) for k, p in paths.items()}, "replay inputs changed")
    report = dict(hashes=hashes, cases=cases, seal=SEAL, yosys=version("yosys", "-V"),
                  iverilog=version("iverilog", "-V"))
    with args.out.open("x") as out:
        json.dump(report, out, indent=2, sort_keys=True)
        out.write("\n")
    if args.compare:
        prior = json.loads((HERE / "chip.json").read_bytes())
        for build in ("old", "compiler"):
            prior["hashes"][build] = hashes[build]
        require(prior == report, "different model, tools or Ledger result")


if __name__ == "__main__":
    main()
