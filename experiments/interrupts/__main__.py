"""Replay machine interrupts, paired polling firmware and protected claim reads."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..interconnect.measure import inventory
from ..mcu import replay, wiring as board
from ..mcu.faults import Fault, mutations
from ..mcu.measure import COMBINATIONAL
from ..stage7a.runner import invoke, success
from ..syntax.verify_rtl import run
from . import audit, controller, firmware, generate, local, system, timer, wiring

UNITS = dict(local=local, mtime=timer.Mtime, msip=timer.Msip,
             irq1=controller.unit(1), irq4=controller.unit(4), irq32=controller.unit(32))

FAULTS = {"IrqCore32": {
    "withdraw": Fault("boundary = at_fetch & !held_fetch", "boundary = at_fetch",
                      240, "req_valid", 1, 0, "before"),
    "priority": Fault("2147483659", "2147483651", 37, "mcause", 0x8000000b, 0x80000003,
                      child="IrqCsr"),
    "read": Fault("csr.legal ? csr.old_value : load", "csr.legal ? 0 : load",
                  25, "rd_data", 0x888, 0),
}}


def check_unit(work, name, binaries, quick):
    unit = UNITS[name]
    sources = {"ApbIrq": controller.source(int(name[3:]))} if name.startswith("irq") else None
    directory = "rv32" if unit is local else "interrupts"
    design = replay.leaf(work, unit, directory=directory, sources=sources)
    rows, details = unit.suite()
    result, _ = replay.run(work, binaries, design, rows, quick=quick)
    result["events"] = details
    if not quick and unit is local:
        result["faults"] = mutations(work, unit, binaries, cases=FAULTS, directory="rv32")
    if not quick and name == "irq4":
        # The other three sizes already have full RTL and netlist replays.
        sweep = {}
        for count in range(1, 33):
            if f"irq{count}" in UNITS:
                continue
            extra = controller.unit(count)
            design = replay.leaf(work, extra, sources={"ApbIrq": controller.source(count)})
            sweep[count], _ = replay.run(work, binaries, design, extra.suite()[0], quick=True)
        result["additional_sizes"] = sweep
    return result


def check_system(work, name, binaries, quick):
    profile, base, polling = generate.config(name)
    design = generate.project(work, name)
    image, info = firmware.build(work / "firmware", base, polling=polling)
    rows = system.trace(image, base)

    def check(observed):
        return audit.audit(observed, image, base, polling)

    result, mapping = replay.run(work, binaries, design, rows, quick=quick, audit=check)
    result["firmware"] = info
    result["manifest_sha256"] = sha256((work / "project.json").read_bytes()).hexdigest()
    args = replay.command(work, "Mcu")
    cmd = [binaries["interpreter"], *args]
    ir = json.loads(success(invoke(work, cmd, "--emit", "ir")))
    (work / "clock.xdlt").write_text("timing for Mcu { clock clk = 10ns }\n")
    timing = json.loads(success(invoke(work, cmd, "--emit", "timing", "--timing", "clock.xdlt")))
    result["counts"] = inventory(ir, mapping, timing, "Mcu", design[1], 28, COMBINATIONAL)
    result["bindings"] = board.check(profile, mapping, expected_graph=design[1])
    result["decode"] = wiring.check(profile, mapping, ir)
    if not quick:
        for engine, compiler in binaries.items():
            actual = audit.live(work, [compiler, *args], engine, rows, image, base, polling)
            if actual != result["observations"]:
                raise ValueError(f"{engine}: live interrupt trace differs from replay")
        result["interactive"] = list(binaries)
        if not polling:
            bad, trap = audit.narrow_claim(image, base)
            guard, _ = replay.run(work, binaries, design, bad, quick=True)
            result["narrow_claim"] = trap | dict(vectors_sha256=guard["vectors_sha256"])
    return result


def compare(projects):
    for name, other in (("irq", "poll"), ("moved", "poll_moved")):
        if projects[name]["sources"] != projects[other]["sources"]:
            raise ValueError(f"{name}: polling changed the hardware")
    for name, project in projects.items():
        actual = project["observations"]
        if actual["ram_sha256"] != projects["irq"]["observations"]["ram_sha256"]:
            raise ValueError(f"{name}: RAM signature differs")
        original = "poll" if name.startswith("poll") else "irq"
        if actual != projects[original]["observations"]:
            raise ValueError(f"{name}: address relocation changed event timing")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", required=True, type=Path)
    parser.add_argument("--orc", type=Path, help="also require explicit ORC execution")
    parser.add_argument("--quick", action="store_true", help="Xumi only, irq by default")
    parser.add_argument("--only", choices=(*UNITS, *generate.PROFILES))
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    binaries = {"interpreter": args.compiler.resolve(strict=True)}
    if args.orc:
        binaries["orc"] = args.orc.resolve(strict=True)
    if args.json and args.json.resolve() in binaries.values():
        parser.error("choose a separate output path")

    def builds():
        return {engine: sha256(binary.read_bytes()).hexdigest() for engine, binary in binaries.items()}

    tools = [run(Path.cwd(), binaries["interpreter"], "--version").splitlines()[0]]
    if not args.quick:
        tools.extend(run(Path.cwd(), t, "-V").splitlines()[0] for t in ("iverilog", "yosys"))
    report = dict(quick=args.quick, binaries=builds(), tools=tools, units={}, projects={})
    cases = ["irq"] if args.quick else [*UNITS, *generate.PROFILES]
    for name in ([args.only] if args.only else cases):
        section, check = ("units", check_unit) if name in UNITS else ("projects", check_system)
        with TemporaryDirectory() as tmp:
            result = check(Path(tmp), name, binaries, args.quick)
        report[section][name] = result
        print(f"{name}: {result['samples']} samples, {result['children']} children, "
              f"{len(binaries) + (0 if args.quick else 4)} paths", flush=True)
    if builds() != report["binaries"]:
        raise ValueError("compiler changed during run")
    if not args.quick and not args.only:
        compare(report["projects"])
    if args.json:
        args.json.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
