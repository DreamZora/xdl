"""Replay the original AXI4-Lite end of R5 on the native RAM/ROM MCU."""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import platform
import shutil
from tempfile import TemporaryDirectory

from ..axi_lite.replay import simulation
from ..stage7d.measure import digest, version
from ..stage8b.system import audit, mcu, prepare
from ..stage8b.system.runner import structure
from . import compare, native

PROFILES = ("poll", "irq")
ARCHIVE = Path(__file__).with_name("results.json")


def summary(trace):
    events = [event.key() for event in trace.events]
    encoded = json.dumps(events, separators=(",", ":")).encode()
    return dict(counts=dict(Counter(event.kind for event in trace.events)),
                ordered_sha256=sha256(encoded).hexdigest(), tx=list(trace.tx),
                rom_sha256=sha256(trace.rom).hexdigest(), ram_sha256=sha256(trace.ram).hexdigest())


def run_case(work, profile, *, compiler=None, rebuild=False):
    case = prepare(work, "r6a2", profile, rebuild=rebuild)
    original = json.loads((mcu.ARCHIVE / "storage-system.json").read_text())
    name = "r6a2/" + profile
    inputs = dict(samples=case.samples, scan=mcu.SIZE//4,
                  vectors_sha256=digest(work / "vectors.jsonl"),
                  final_sha256=sha256(case.reference.final).hexdigest())
    if inputs != original["inputs"][name]:
        raise ValueError(f"{profile}: different 8b.4 stimulus or final RAM")
    expected = native(case.rows, case.samples)
    actual = expected
    if compiler:
        cmd = [compiler, *case.args]
        bindings = structure(work, cmd, case)
        if any(value != original["projects"][name][key] for key, value in bindings.items()):
            raise ValueError(f"{profile}: different clock, storage or source")
        observed = simulation(work, cmd, "interpreter", case.rows)
        audit.check(case, observed)
        actual = native(observed, case.samples)
        compare(expected, actual)
    return dict(inputs=inputs, events=summary(actual), active_master="m0",
                firmware_sha256=case.record["firmware"]["image_sha256"],
                original_manifest_sha256=case.record["manifest_sha256"])


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    cli.add_argument("--quick", action="store_true", help="use reviewed bytes instead of rebuilding both ELF files")
    cli.add_argument("--json", type=Path)
    args = cli.parse_args()
    compiler = args.compiler.resolve(strict=True)
    info = dict(xumi=version(compiler, "--version"), xumi_sha256=digest(compiler),
                python=platform.python_version())
    if not args.quick:
        linker = "ld.lld-21" if shutil.which("ld.lld-21") else "ld.lld"
        info["firmware"] = {tool: version(tool, "--version") for tool in
                            ("clang", linker, "llvm-objcopy", "llvm-objdump", "llvm-readelf", "llvm-nm")}
    projects = {}
    for profile in PROFILES:
        with TemporaryDirectory(prefix="xumi-r5-") as tmp:
            result = run_case(Path(tmp), profile, compiler=compiler, rebuild=not args.quick)
        print(profile, "interpreter PASS", result["events"]["counts"])
        projects[profile] = result
    if digest(compiler) != info["xumi_sha256"]:
        raise ValueError("compiler changed during replay")
    report = dict(engine="interpreter", tools=info, rebuilt=not args.quick, projects=projects)
    if args.json:
        args.json.parent.mkdir(exist_ok=True, parents=True)
        args.json.write_text(json.dumps(report, indent=2, sort_keys=True)+"\n")


if __name__ == "__main__":
    main()
