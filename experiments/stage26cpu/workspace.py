"""Build a second R8 layout with a versioned root -> machine -> pipeline package chain."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from xdl_tools.project.manifest import ProjectError, encoded, library_flags, resolve

from ..r8 import system
from ..stage5.runner import edit
from ..stage7d.measure import digest
from . import audit, project
from .project import Build, HERE, PINS
from .stimulus import CASES, Stimulus, pack, trace_digest

CPU = """version = 1
top = "PipeCore32"
source = "lib/soc/cpu/core/PipeCore32.xdl"
libs = ["lib/soc/cpu/core/RegFile.xdl", "lib/soc/cpu/core/IrqCsr.xdl"]

[package]
name = "pipeline"
version = "1.0.0"

[libraries]
"soc.cpu.ops" = "lib/soc/cpu/ops/entry.xdl"
"""
MACHINE = """version = 1
top = "DmaSoc"
source = "boards/{mode}/System.xdl"

[package]
name = "machine"
version = "1.0.0"

[dependencies]
pipeline = {{ path = "pipeline.toml", version = "1.0.0" }}

[libraries]
"soc.bus.lite" = "lib/soc/bus/lite/entry.xdl"
"soc.mem.store" = "lib/soc/mem/store/entry.xdl"
"soc.dma" = "lib/soc/dma/entry.xdl"
"""
ROOT = """version = 1
top = "R8Top"
source = "tops/{mode}/Top.xdl"

[dependencies]
machine = {{ path = "machine-{mode}.toml", version = "1.0.0" }}

[libraries]
"io.serial" = "lib/io/serial/entry.xdl"
"""


def materialize(work, mode, dirty):
    original = project.flat(work/"flat", mode, dirty)
    project.libraries(work, mode, original)
    board = work/"boards"/mode
    top = work/"tops"/mode
    # The package sources call each other directly. All other edges remain explicit imports.
    soc = edit((board/"DmaSoc.xdl").read_text(), "import soc.cpu.core\n", "")
    root = edit((top/"R8Top.xdl").read_text(), "import soc.board\n", "")
    (board/"System.xdl").write_text(edit(soc, "core.PipeCore32(", "PipeCore32("))
    (top/"Top.xdl").write_text(edit(root, "board.DmaSoc(", "DmaSoc("))
    project.install(work/"pipeline.toml", CPU)
    machine = MACHINE.format(mode=mode)
    if mode == "handoff":
        machine += '"soc.mem.cache" = "lib/soc/mem/cache/entry.xdl"\n'
    (work/f"machine-{mode}.toml").write_text(machine)
    manifest = work/f"{mode}.toml"
    manifest.write_text(ROOT.format(mode=mode))
    return manifest


def locked(path, compiler, *, create=False):
    unit = resolve(path, compiler=compiler)
    if create:
        with unit.lockfile.open("xb") as lock:
            lock.write(encoded(unit.lock()))
    unit.verify_lock()
    if set(unit.units()) != {"@root", "machine", "pipeline"} or "soc.cpu.ops" not in unit.libraries:
        raise ValueError("lost CPU package")
    args = [unit.relative(unit.source)]
    for file in unit.libs:
        args.extend(["--lib", unit.relative(file)])
    args += library_flags(unit.library_paths())
    # xdl.toml does not carry ROM or RAM images. Supply them explicitly to the simulator.
    args += ["--image", "CODE=code.hex", "--image", "DATA=data.hex"]
    return Build(path.parent, args)


def rejections(work, compiler):
    def reject(mode, expected):
        try:
            locked(work/f"{mode}.toml", compiler)
        except ProjectError as error:
            if error.code != expected:
                raise
            return error.code
        raise ValueError(f"invalid {mode} workspace accepted, expected {expected}")

    # Even changed whitespace in private source invalidates the cached board, but not the direct one.
    cache = work/"lib/soc/mem/cache/CacheLine.xdl"
    line = cache.read_text()
    try:
        cache.write_text(line+"\n")
        locked(work/"off.toml", compiler)
        stale = reject("handoff", "E_LOCK")
    finally:
        cache.write_text(line)
    # Both configurations refer to the very same implementation of the CPU.
    alu = work/"lib/soc/cpu/ops/Alu32.xdl"
    original = alu.read_text()
    try:
        alu.write_text(original+"\n")
        shared = {mode: reject(mode, "E_LOCK") for mode in ("handoff", "off")}
    finally:
        alu.write_text(original)
    # A binding in the caller must not rescue a missing import in the pipeline package.
    pipeline = work/"pipeline.toml"
    root = work/"handoff.toml"
    binding = CPU.split("[libraries]\n")[1]
    current = root.read_text()
    try:
        pipeline.write_text(edit(CPU, binding, ""))
        root.write_text(current+binding)
        borrowed = reject("handoff", "E_IMPORT")
        pipeline.write_text(edit(CPU, 'version = "1.0.0"', 'version = "1.0.1"'))
        root.write_text(current)
        version = reject("handoff", "E_PACKAGE")
    finally:
        pipeline.write_text(CPU)
        root.write_text(current)
    for mode in ("handoff", "off"):
        locked(work/f"{mode}.toml", compiler)
    return dict(private_cache=stale, shared_alu=shared, borrowed=borrowed, version=version)


def review(base, compiler, archive):
    report = dict(compiler_sha256=digest(compiler), layouts={}, faults={})
    for dirty in (True, False):
        work = base/("dirty" if dirty else "original")
        for mode in ("off", "handoff"):
            path = materialize(work, mode, dirty)
            design = locked(path, compiler, create=True)
            key = f"{work.name}/{mode}"
            entry = dict(args=design.args, lock=digest(path.with_suffix(".lock")), events={})
            report["layouts"][key] = entry
            for image in ("CODE", "DATA"):
                if digest(work/(image.lower()+".hex")) != archive["projects"][key]["images"][image]:
                    raise ValueError(f"{key} changed {image}")
            if dirty:
                for case in CASES:
                    if case.mode != mode:
                        continue
                    s = Stimulus(case)
                    rows = s.capture(design, compiler)
                    audit.inspect(s, rows)
                    expected = archive["cases"][case.name]["outputs_sha256"]
                    if trace_digest(pack(PINS, rows)) != expected:
                        raise ValueError(f"{case.name} disagrees with flat run")
                    entry["events"][case.name] = len(rows)
            else:
                log = work/f"{mode}.jsonl"
                with log.open("w") as out:
                    trace = system.capture(compiler, work, design.args, record=out)
                system.inspect(trace, mode)
                if digest(log) != archive["original"][mode]["sha256"]:
                    raise ValueError(f"{key} changed original firmware trace")
                log.unlink()
                entry["events"]["boot"] = len(trace.external)+len(trace.rom)
            print(key, entry["events"], flush=True)
        report["faults"][work.name] = rejections(work, compiler)
    if digest(compiler) != report["compiler_sha256"]:
        raise ValueError("compiler changed")
    return report


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=Path("target/p20/default/release/xdl"))
    cli.add_argument("--archive", type=Path, default=HERE/"results.json")
    cli.add_argument("--out", type=Path, help="keep generated projects in a new directory")
    cli.add_argument("--save", type=Path)
    cli.add_argument("--compare", type=Path)
    args = cli.parse_args()
    with TemporaryDirectory(prefix="xdl-stage26workspace-") as tmp:
        base = Path(tmp)
        if args.out:
            args.out.mkdir(parents=True)
            base = args.out.resolve()
        result = review(base, args.compiler.resolve(strict=True), json.loads(args.archive.read_bytes()))
    if args.compare:
        expected = json.loads(args.compare.read_bytes())
        for key in ("layouts", "faults"):
            if result[key] != expected[key]:
                raise ValueError(f"{key} differ from {args.compare}")
    if args.save:
        args.save.write_text(json.dumps(result, indent=2, sort_keys=True)+"\n")


if __name__ == "__main__":
    main()
