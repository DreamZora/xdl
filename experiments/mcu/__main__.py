"""Run the APB leaves, polling firmware, scaling and watchdog reboot."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..stage7a.runner import invoke, success
from ..syntax.verify_rtl import run
from . import audit, bridge, faults, firmware, generate, live, replay, system, wiring

UNITS = {"bridge": bridge, **system.parts("full")}
PROJECTS = (*generate.PROFILES, "reboot")


def check_unit(work, name, binaries, quick):
    unit = UNITS[name]
    rows, details = unit.suite()
    result, _ = replay.run(work, binaries, replay.leaf(work, unit), rows, quick=quick,
                           audit=bridge.audit if unit is bridge else None)
    result["events"] = details
    if not quick:
        result["faults"] = faults.mutations(work, unit, binaries)
    return result


def check_project(work, name, binaries, quick):
    reboot = name == "reboot"
    profile = "full" if reboot else name
    design = replay.project(work, profile)
    image, info = firmware.build(work / "firmware", profile != "basic",
                                 0x2000 if profile == "moved" else 0x1000)
    rows = system.trace(profile, image, reboot=reboot)
    check = live.restart if reboot else lambda observed: audit.audit(profile, observed)
    result, mapping = replay.run(work, binaries, design, rows, quick=quick, audit=check)
    result["firmware"] = info
    result["manifest_sha256"] = sha256((work / "project.json").read_bytes()).hexdigest()
    args = replay.command(work, "Mcu")
    cmd = [binaries["interpreter"], *args]
    result["bindings"] = wiring.check(profile, mapping)
    result["decode"] = wiring.decode(profile, json.loads(success(invoke(work, cmd, "--emit", "ir"))))
    if reboot:
        for engine, compiler in binaries.items():
            if live.closed_loop(work, [compiler, *args], engine, rows, image) != result["observations"]:
                raise ValueError(f"{engine}: live watchdog restart differs from fixed replay")
        result["interactive"] = list(binaries)
    if not quick and name in ("full", "scale"):
        result["wiring_faults"] = wiring.faults(work, profile, cmd)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", required=True, type=Path)
    parser.add_argument("--orc", type=Path, help="also require the explicit LLVM ORC engine")
    parser.add_argument("--quick", action="store_true",
                        help="Xumi only, basic MCU by default, no RTL, synthesis or mutations")
    parser.add_argument("--only", choices=(*UNITS, *PROJECTS), help="run just one profile")
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    binaries = {"interpreter": args.compiler.resolve(strict=True)}
    if args.orc:
        binaries["orc"] = args.orc.resolve(strict=True)
    if args.json and args.json.resolve() in binaries.values():
        parser.error("choose a separate output path")

    def builds():
        return {key: sha256(p.read_bytes()).hexdigest() for key, p in binaries.items()}

    tools = [run(Path.cwd(), binaries["interpreter"], "--version").splitlines()[0]]
    if not args.quick:
        tools.extend(run(Path.cwd(), k, "-V").splitlines()[0] for k in ("iverilog", "yosys"))
    report = dict(quick=args.quick, binaries=builds(), tools=tools, units={}, projects={})
    cases = ["basic"] if args.quick else [*UNITS, *PROJECTS]
    for name in ([args.only] if args.only else cases):
        key, check = ("units", check_unit) if name in UNITS else ("projects", check_project)
        with TemporaryDirectory() as temp:
            result = check(Path(temp), name, binaries, args.quick)
        report[key][name] = result
        print(f"{name}: {result['samples']} samples, {result['children']} child instances, "
              f"{len(binaries) + (0 if args.quick else 4)} paths", flush=True)
    if builds() != report["binaries"]:
        raise ValueError("compiler changed during run")
    if not args.quick and not args.only:
        images = {report["projects"][name]["firmware"]["elf_sha256"]
                  for name in ("full", "scale", "scale_plus", "reboot")}
        if len(images) != 1:
            raise ValueError("full firmware changed between configurations")
    if args.json:
        args.json.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
