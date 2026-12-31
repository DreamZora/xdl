"""Replay the original firmware on NativeMcu and verify storage-only edits."""
import argparse
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from ...stage7d.measure import digest, version
from ..mcu import PROFILES
from . import edits
from .endpoints import run_endpoint
from .runner import verify

CASES = [f"{stage}/{profile}" for stage, profiles in PROFILES.items() for profile in profiles]


def tools(compiler, orc, build, hardware):
    info = dict(compiler_sha256=digest(compiler))
    if orc:
        info["orc_sha256"] = digest(orc)
    if build:
        linker = "ld.lld-21" if shutil.which("ld.lld-21") else "ld.lld"
        info["firmware"] = [version(k, "--version") for k in ("clang", linker, "llvm-objcopy")]
    if hardware:
        info.update(yosys=version("yosys", "-V"), iverilog=version("iverilog", "-V"),
                    vvp=version("vvp", "-V"))
    return info


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--orc", type=Path, help="require explicit rejection from an LLVM build")
    parser.add_argument("--build", action="store_true", help="rebuild and audit the ELF images")
    parser.add_argument("--hardware", action="store_true",
                        help="also replay both isolated endpoints on all four outputs")
    parser.add_argument("--only", choices=CASES, action="append")
    parser.add_argument("--json", type=Path)
    parser.add_argument("--cost", type=Path, help="save single-pass V1 response times separately")
    args = parser.parse_args()
    if args.cost and args.json and args.cost.resolve() == args.json.resolve():
        parser.error("--cost and --json require separate files")
    cases = list(dict.fromkeys(args.only or CASES))
    if args.cost and "r6a2/irq" not in cases:
        parser.error("edit measurements require r6a2/irq")
    compiler = args.compiler.resolve(strict=True)
    orc = args.orc.resolve(strict=True) if args.orc else None
    info = tools(compiler, orc, args.build, args.hardware)
    report = dict(tools=info, projects={}, inputs={}, endpoints={})
    for name in cases:
        inputs, project = verify(compiler, *name.split("/"), rebuild=args.build, orc=orc)
        report["inputs"][name] = inputs
        report["projects"][name] = project
        print(f"{name} {inputs['samples']}+{inputs['scan']} interpreter PASS", flush=True)
    costs = {}
    if "r6a2/irq" in cases:
        report["edits"], costs = edits.measure(compiler)
        print("r6a2/irq cold and warm image edits PASS", flush=True)
    for unit in ("BootRom", "ScratchRam"):
        with TemporaryDirectory(prefix="xumi-target-") as tmp:
            result = run_endpoint(Path(tmp), compiler, unit == "BootRom", hardware=args.hardware)
            report["endpoints"][unit] = result
            print(unit, "interpreter", *result["targets"], "PASS", flush=True)
    if info != tools(compiler, orc, args.build, args.hardware):
        raise ValueError("tools changed during replay")
    for path, data in ((args.json, report), (args.cost, costs)):
        if path:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(data, indent=2, sort_keys=True)+"\n")


if __name__ == "__main__":
    main()
