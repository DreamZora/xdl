"""Replay the machine-mode leaves, trap firmware and unmodified R4c poller."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..interconnect.measure import inventory
from ..mcu import audit as poll_audit, firmware as poll, system as board
from ..mcu import live, replay, wiring
from ..mcu.faults import mutations
from ..mcu.measure import COMBINATIONAL
from ..stage7a.runner import invoke, success
from ..syntax.verify_rtl import run
from . import audit, compat, csr, firmware, generate, local, system
from .faults import CASES, aligned_fault

UNITS = {"csr": csr, "local": local, "rv32i": local}


def check_unit(work, name, binaries, quick):
    unit = UNITS[name]
    design = replay.leaf(work, unit, directory="rv32")
    rows, details = compat.suite(work) if name == "rv32i" else unit.suite()
    result, _ = replay.run(work, binaries, design, rows, quick=quick)
    result["events"] = details
    if not quick and name != "rv32i":
        result["faults"] = mutations(work, unit, binaries, cases=CASES, directory="rv32")
        if unit is csr:
            # Exhaust address permissions separately from the RTL schedule.
            sweep, _ = replay.run(work, binaries, design, csr.sweep(), quick=True)
            result["address_sweep"] = sweep
    return result


def poll_rows(image):
    # Freeze the old core's entire schedule, including the second master's
    # traffic. No new observations may change during the polling program.
    extra = dict(trap=0, csr_read=0, csr_write=0, **csr.RESET)
    return [(ins, after | extra, before | extra)
            for ins, after, before in board.trace("full", image)]


def check_system(work, name, binaries, quick):
    base = 0x2000 if name == "moved" else 0x1000
    profile = "moved" if name == "moved" else "full"
    design = generate.project(work, name)
    if name == "poll":
        image, info = poll.build(work / "firmware", True)
        rows = poll_rows(image)

        def check(observed):
            return poll_audit.audit("full", observed)
    else:
        image, info = firmware.build(work / "firmware", base)
        rows = system.trace(image, base)

        def check(observed):
            return audit.audit(observed, image, base)

    result, mapping = replay.run(work, binaries, design, rows, quick=quick, audit=check)
    result["firmware"] = info
    result["manifest_sha256"] = sha256((work / "project.json").read_bytes()).hexdigest()
    args = replay.command(work, "Mcu")
    cmd = [binaries["interpreter"], *args]
    ir = json.loads(success(invoke(work, cmd, "--emit", "ir")))
    (work / "clock.xdlt").write_text("timing for Mcu { clock clk = 10ns }\n")
    timing = json.loads(success(invoke(work, cmd, "--emit", "timing", "--timing", "clock.xdlt")))
    result["counts"] = inventory(ir, mapping, timing, "Mcu", design[1], 25, COMBINATIONAL)
    result["bindings"] = wiring.check(profile, mapping, expected_graph=design[1])
    result["decode"] = wiring.decode(profile, ir)
    if name != "poll" and not quick:
        for engine, compiler in binaries.items():
            actual = live.drive_board(work, [compiler, *args], engine, rows, image,
                                      base, firmware.ram(base), check)
            if actual != result["observations"]:
                raise ValueError(f"{engine}: live exception trace differs from replay")
        result["interactive"] = list(binaries)
        if name == "traps":
            result["fault"] = aligned_fault(work, binaries, design[0], rows, info)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", required=True, type=Path)
    parser.add_argument("--orc", type=Path, help="also require explicit ORC execution")
    parser.add_argument("--quick", action="store_true", help="XDL only, traps by default")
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
    cases = ["traps"] if args.quick else [*UNITS, *generate.PROFILES]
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
        projects = report["projects"]
        if projects["traps"]["sources"] != projects["poll"]["sources"]:
            raise ValueError("polling changed the hardware")
    if args.json:
        args.json.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
