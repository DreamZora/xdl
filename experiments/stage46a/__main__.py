"""Regenerate the 46a library checks without changing any input files."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from experiments.legacy_release import source as v1_source
from ..axi_lite.replay import simulation
from ..baselines.runner import check_fault
from ..rtl_map.audit import require
from ..stage5.runner import edit
from ..stage6a.oracle import vectors_text
from ..stage7a.runner import invoke
from ..stage7d.measure import digest
from ..stage22.project import refusal
from ..syntax.verify_rtl import ROOT
from .hardware import hardware
from .oracle import PARAMS, encoder, stream, uart
from .projects import FAULTS, FILES, STD, audit, boundaries, project

REPORT = Path(__file__).with_name("results.json")


@dataclass
class Build:
    case: object
    variant: str

    @property
    def key(self):
        return self.case.key + "." + self.variant

    def exercise(self, binary, quick, orc):
        with TemporaryDirectory(prefix="xumi-queues-") as temp:
            work = Path(temp)
            case, cmd, graph, paths = project(work, binary, self.case, self.variant)
            fault = None
            if self.variant == "fault":
                old, new, fault = FAULTS[self.case.name]
                source = work / STD / (self.case.name + ".xum")
                source.write_text(edit(source.read_text(), old, new))
            sources = audit(work, cmd, case, graph, paths)
            vectors = work / "vectors.jsonl"
            vectors.write_text(vectors_text(case))
            report = dict(edges=len(case.vectors), vectors=digest(vectors),
                          project=sha256(json.dumps(sources, sort_keys=True).encode()).hexdigest())
            if fault:
                proc = invoke(work, cmd, "--sim", vectors.name)
                if fault[-1] is None:
                    require(proc.returncode == 1 and len(proc.stdout.splitlines()) == 1 and
                            "E_UNINITIALIZED: sample 2: unknown bits on output data_out" in proc.stderr,
                            f"undetected FIFO mutation {proc.stderr}")
                else:
                    check_fault(proc, cmd, case, fault)
                report["first_difference"] = list(fault)
            else:
                simulation(work, cmd, "interpreter", case.vectors)
            if orc:
                jit = [orc, *cmd[1:]]
                if any("Fifo$W$" in name for name in graph):
                    refusal(work, [*jit, "--sim", vectors.name, "--engine", "orc"],
                            "E_TARGET", "LLVM ORC does not support memory cells")
                    report["orc"] = "memory_rejected"
                elif fault:
                    proc = invoke(work, jit, "--sim", vectors.name, "--engine", "orc")
                    check_fault(proc, jit, case, fault)
                    report["orc"] = "detected"
                else:
                    simulation(work, jit, "orc", case.vectors)
                    report["orc"] = "passed"
            if not quick:
                report["hardware"] = hardware(work, cmd, case, graph, fault)
            return self.key, report


def builds():
    for name, configs in PARAMS.items():
        for p in configs:
            case = stream(name, p)
            yield Build(case, "library")
            if p == configs[0]:
                yield Build(case, "fault")
    yield Build(stream("SampleTap", {}), "library")
    for constructor in (uart, encoder):
        case, _ = constructor()
        for variant in ("base", "library"):
            yield Build(case, variant)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=ROOT / "target/release/xumi")
    parser.add_argument("--orc", type=Path, help="additional LLVM-enabled binary")
    parser.add_argument("--jobs", type=int, default=3)
    parser.add_argument("--quick", action="store_true", help="omit all HDL tools")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--compare", action="store_true")
    action.add_argument("--json", type=Path)
    args = parser.parse_args()
    if args.quick and args.compare:
        parser.error("--compare requires the hardware checks")
    binary = args.compiler.resolve(strict=True)
    report = dict(compiler=digest(binary), library={str(p): digest(v1_source(p)) for p in FILES})
    orc = args.orc.resolve(strict=True) if args.orc else None
    if orc:
        report["orc"] = digest(orc)
    if not args.quick:
        report["tools"] = {program: subprocess.check_output([program, "-V"], text=True,
                           stderr=subprocess.STDOUT).splitlines()[0] for program in ("yosys", "iverilog")}
    with TemporaryDirectory() as temp:
        report["errors"] = boundaries(Path(temp), binary, stream("SampleTap", {}))
    runs = report["runs"] = {}
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        for key, result in pool.map(lambda build: build.exercise(binary, args.quick, orc), builds()):
            runs[key] = result
            print(key, result.get("first_difference", result["edges"]), flush=True)
    require(report["compiler"] == digest(binary), "compiler changed during checks")
    if orc:
        require(report["orc"] == digest(orc), "ORC binary changed during checks")
    if args.json:
        args.json.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    if args.compare:
        expected = json.loads(REPORT.read_text())
        if orc:
            expected["orc"] = report["orc"]
        else:
            del expected["orc"]
            for run in expected["runs"].values():
                del run["orc"]
        require(report == dict(expected, compiler=report["compiler"]), "46a evidence differs")
    print(len(runs), "builds,", len(report["errors"]), "boundary checks")


if __name__ == "__main__":
    main()
