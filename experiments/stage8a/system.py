"""Read back, check and replay the R6a firmware on both RTL and both RTLIL targets."""
import argparse
from dataclasses import replace
import json
from pathlib import Path
import platform
from tempfile import TemporaryDirectory

from ..mcu.replay import files
from ..stage5.runner import edit
from ..stage7d.measure import digest, version
from ..syntax.check import packed
from ..syntax.verify_rtl import ToolFailure
from .system_cases import IRQ, TRAPS, byte_fault, prepare, vectors_hash
from .system_netlist import TARGETS, build, play
from .system_sources import mapped


def replay_pair(work, compiler, cases, target, quick):
    first = cases[0]
    for case in cases[1:]:
        if case.report["sources"] != first.report["sources"]:
            raise ValueError("polling firmware changed the hardware")
    folder = work / f"{first.name}-{target}"
    result, cost = build(folder, compiler, first, target, synthesize=not quick)
    for netlist in ([False] if quick else [False, True]):
        stage = "synthesized" if netlist else "raw"
        times = cost["replay_ns"][stage] = {}
        for case in cases:
            times[case.name] = play(folder, case, target, case.rows, netlist=netlist)
        if not quick:
            times["narrow"] = play(folder, first, target, first.narrow, netlist=netlist)
    result.update(profiles=[c.name for c in cases], replays=list(cost["replay_ns"]))
    return result, cost


def mutate(work, case, filename, before, after):
    """Use a private source copy. Leave the signed inputs and valid exports intact."""
    folder = work / filename
    folder.mkdir()
    for path in case.folder.glob("*.xum"):
        (folder / path.name).write_bytes(path.read_bytes())
    path = folder / filename
    original = path.read_text()
    path.write_text(edit(original, before, after))
    line = original[:original.index(before)].count("\n") + 1
    return replace(case, folder=folder), dict(source=filename, line=line, sha256=digest(path))


def corrupt_sources(work, compiler, case, targets):
    bad, record = mutate(work, case, "Mcu.xum", "i2c.i2c_irq, spi.spi_irq", "spi.spi_irq, i2c.i2c_irq")
    expected = "Mcu.controller.sources[2] expected spi.spi_irq"
    for target in targets:
        try:
            build(work / f"swap-{target}", compiler, bad, target, synthesize=False, check_rtl=False)
        except ValueError as exc:
            if str(exc) != expected:
                raise
        else:
            raise ValueError(f"{target}: interchanged controller bits passed")
    if tuple(targets) == TARGETS:
        record["netmap"] = mapped(work, compiler, bad, "swap", change=record)
    return record | dict(diagnostic=expected, targets=targets)


def corrupt_address(work, compiler, case, targets):
    rows, event = byte_fault(case)
    bad, record = mutate(work, case, event["source"], "fetch_wait ? ip : alu.y",
                         "fetch_wait ? ip : (alu.y & 4294967292)")
    pins = case.design[0]
    inputs = packed({k: w for k, w in pins.inputs.items() if k != "clk"}, rows[-1][0])
    marker = (f"sample {event['sample']}: mtval={event['actual']:032b} "
              f"expected_mtval={event['expected']:032b} inputs={inputs}")
    for target in targets:
        if case.name == "traps":
            # The IRQ image already ran on all correct artifacts, including the
            # narrow read. Check the legacy trap prefix here before changing it.
            original = work / f"original-{target}"
            build(original, compiler, case, target, synthesize=False)
            play(original, case, target, rows)
        folder = work / f"aligned-{case.name}-{target}"
        build(folder, compiler, bad, target, synthesize=False, check_rtl=False)
        try:
            play(folder, bad, target, rows)
        except ToolFailure as exc:
            if exc.tool != "vvp" or exc.code != 1 or marker not in str(exc):
                raise
        else:
            raise ValueError(f"{target}: missed {case.name} mtval corruption")
    if tuple(targets) == TARGETS:
        record["netmap"] = mapped(work, compiler, bad, f"aligned-{case.name}", change=record | event)
    return record | event | dict(targets=targets, base_elf_sha256=case.report["firmware"]["elf_sha256"],
                                 vectors_sha256=vectors_hash(rows))


def compare(work, compiler, targets, quick):
    tools = [version(compiler, "--version"), version("yosys", "-V"), version("iverilog", "-V")]
    report = dict(compiler=digest(compiler), tools=tools, quick=quick, targets=targets,
                  reference_sha256={IRQ.name: digest(IRQ)}, projects={}, builds={}, netmaps={})
    costs = dict(compiler=report["compiler"], tools=tools, platform=platform.platform(), builds={})
    pairs = [("irq",)] if quick else [("irq", "poll"), ("moved", "poll_moved")]
    for profiles in pairs:
        cases = [prepare(work / name, name) for name in profiles]
        for case in cases:
            report["projects"][case.name] = case.report
        if profiles[0] == "irq":
            irq = cases[0]
        results = report["builds"][profiles[0]] = {}
        times = costs["builds"][profiles[0]] = {}
        for target in targets:
            results[target], times[target] = replay_pair(work, compiler, cases, target, quick)
            print(f"{'+'.join(profiles)} {target}: {sum(len(c.rows) for c in cases)} samples, "
                  f"{results[target]['bytes']} bytes, {results[target]['replays']}", flush=True)
        if tuple(targets) == TARGETS:
            report["netmaps"][profiles[0]] = mapped(work, compiler, cases[0], profiles[0])
    if not quick:
        report["reference_sha256"][TRAPS.name] = digest(TRAPS)
        legacy = prepare(work / "traps", "traps")
        report["faults"] = {
            "sources": corrupt_sources(work, compiler, irq, targets),
            "claim": corrupt_address(work, compiler, irq, targets),
            "traps": corrupt_address(work, compiler, legacy, targets),
        }
        print("controller swap, mtval samples 544 and 1856 detected", flush=True)
    for profile, project in report["projects"].items():
        if files(work / profile) != project["sources"]:
            raise ValueError(f"{profile}: input changed during replay")
    if digest(compiler) != report["compiler"]:
        raise ValueError("compiler changed during replay")
    return report, costs


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--target", choices=TARGETS, help="partial check, one output format only")
    parser.add_argument("--quick", action="store_true", help="original IRQ image, before synthesis only")
    parser.add_argument("--json", type=Path)
    parser.add_argument("--cost", type=Path, help="separate one-shot wall times and GNU time peak RSS")
    args = parser.parse_args()
    compiler = args.compiler.resolve(strict=True)
    outputs = [p.resolve() for p in (args.json, args.cost) if p is not None]
    if len(set(outputs)) != len(outputs) or set(outputs) & {IRQ, TRAPS, compiler}:
        parser.error("choose distinct output files, separate from compiler and references")
    targets = [args.target] if args.target else list(TARGETS)
    with TemporaryDirectory() as tmp:
        report, costs = compare(Path(tmp), compiler, targets, args.quick)
    for file, content in ((args.json, report), (args.cost, costs)):
        if file:
            file.write_text(json.dumps(content, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
