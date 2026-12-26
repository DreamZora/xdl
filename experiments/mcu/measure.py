"""Recheck S capacity on a polling RV32I MCU and time complete checked traces.

All cold CLI intervals include process startup and JSON transport. The first CPU
result includes reset through the first commit. The cached interval replays the
same trace on an existing V1 plan, checking the full reply against the cold CLI.
"""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..interconnect.measure import benchmark, build, environment
from ..rv32.contract import BASE
from ..stage7d.measure import digest
from . import firmware, system
from .generate import materialize

# CoreFabric subtree 13, APB bridge and inbox 2, UART subtree 3, GPIO/PWM/timer
# 3, then SPI, I2C and watchdog. Each additional GPIO contributes one child.
CHILDREN = dict(basic=21, full=24, moved=24, scale=100, scale_plus=101)
COMBINATIONAL = {"Alu32", "Decode32", "Imm32", "Lane32"}


def measure(work, name, tools, image):
    top = materialize(work, name)
    ports, graph, _ = system.design(name)
    if top != "Mcu" or top != ports.name:
        raise ValueError(f"{name}: unexpected MCU top {top}")
    sources = [top + ".xdl", *sorted(p.name for p in work.glob("*.xdl") if p.stem != top)]
    project, cmd = build(work, tools["interpreter"], sources, top=top, graph=graph,
                         children=CHILDREN[name], combinational=COMBINATIONAL)
    if name in ("full", "scale"):
        rows, audit = system.suite(name, image)
        commits = [(i, "retire") for i, (pins, _, pre) in enumerate(rows, 1)
                   if not pins["rst"] and pre["retire"]]
        if not commits or rows[commits[0][0] - 1][2]["pc"] != BASE:
            raise ValueError(f"{name}: missing initial commit at the firmware entry")
        # After EXIT the CPU loops until the tester drains its GPIO sweep.
        # Keep those retirements visible but separate from the polling work.
        exit_at = audit["exit_at"]
        boot = sum(i <= exit_at for i, _ in commits)
        if len(commits) != audit["commits"] or any(
                rows[i - 1][2]["insn"] != 0x0000006F for i, _ in commits if i > exit_at):
            raise ValueError(f"{name}: unexpected post-exit instruction or commit count")
        sim = benchmark(work, sources, cmd, tools, rows, "commit", commits)
        sim.update(exit_at=exit_at, commits_through_exit=boot, stop_loop_commits=len(commits) - boot,
                   tester_responses=audit["ports"]["m1"], polls=audit["polls"])
        project["simulation"] = sim
    return project


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--orc", type=Path, help="also require explicit LLVM ORC execution")
    parser.add_argument("--quick", action="store_true", help="measure only the S configuration")
    parser.add_argument("--json", type=Path, required=True)
    args = parser.parse_args()
    tools = dict(interpreter=args.compiler.resolve(strict=True))
    if args.orc:
        tools["orc"] = args.orc.resolve(strict=True)
    report = environment(tools, Path(__file__).with_name("generate.py"))
    with TemporaryDirectory() as tmp:
        image, report["firmware"] = firmware.build(Path(tmp), full=True)
    for name in (["scale"] if args.quick else CHILDREN):
        with TemporaryDirectory() as tmp:
            project = measure(Path(tmp), name, tools, image)
            report["projects"][name] = project
            print(f"{name}: {project['counts']['children']} child instances")
    if any(digest(v) != report["binaries"][k]["sha256"] for k, v in tools.items()):
        raise ValueError("compiler changed during measurement")
    args.json.write_text(json.dumps(report, sort_keys=True, indent=2) + "\n")


if __name__ == "__main__":
    main()
