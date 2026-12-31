"""Run from a project manifest or source plus explicit target package selection."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from xumi_tools.extensions import resolve as resolve_extensions
from xumi_tools.project import check_boundaries, digest, encoded, resolve
from xumi_tools.project.manifest import library_flags, library_options
from xumi_tools.project.sources import images_match, source_graph
from xumi_tools.project.targets import resolve as resolve_target
from .sg13g2 import LIBRARY_PREFIX
from . import LIBRARIES, TYPICAL, mapping, opensta, readback, require, settings
from .constraints import lower


def run(directory, command, *args):
    result = subprocess.run([*command, *args], cwd=directory, timeout=240, text=True,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    require(result.returncode == 0, "E_TOOL",
            f"{command[0]} exited {result.returncode}: {result.stdout[-1600:]}")
    return result.stdout


def export(args, work):
    compiler = args.compiler.resolve(strict=True)
    project = None
    directory = Path.cwd()
    if args.source.suffix == ".toml":
        require(not (args.lib or args.library or args.timing or args.params), "E_INPUT",
                "set libs, libraries, timing and params in the project manifest")
        project = resolve(args.source, compiler=compiler)
        if project.dependencies or project.lockfile.exists():
            project.verify_lock()
        records = project.records()
        directory = project.manifest.parent
        libraries = project.library_paths()
        libs = [project.relative(file) for file in project.libs]
        command = [compiler, project.relative(project.source)]
        for key, path in project.image_paths().items():
            command.extend(["--image", f"{key}={path}"])
        for file in libs:
            command.extend(["--lib", file])
        for file in sorted(project.timing):
            command.extend(["--timing", project.relative(file)])
        for key, value in sorted(project.params.items()):
            command.extend(["-P", f"{key}={value}"])
    else:
        require(args.source.suffix == ".xum", "E_INPUT", "expected .toml or .xum")
        libraries = library_options(args.library)
        libs = args.lib
        command = [compiler, args.source]
        for flag, values in (("--lib", args.lib), ("--timing", args.timing), ("-P", args.params)):
            for value in values:
                command.extend([flag, value])
    command.extend(library_flags(libraries))
    lock = project.target if project else None
    # Only the explicit package task may supply its own default target.
    if args.package and not lock and not args.target:
        args.target = args.package / "target.toml"
    if args.target:
        require(not lock, "E_TARGET", "project already selects [target]")
        target = resolve_target(args.target)
        require(not any(pkg.libs for pkg in target.packages.values()), "E_TARGET",
                "use a project manifest to load target-provided Xumi libraries")
        lock = target.lock()
    require(lock, "E_TARGET", "provide --target manifest.toml or [target] in the project")
    tool = settings(lock)
    compiler_info = dict(version=run(directory, [compiler], "--version").strip(), sha256=digest(compiler))
    sources = source_graph(compiler, directory, command[1], libs, libraries)
    for fmt in ("netmap", "rtlil", "timing"):
        (work/f"design.{fmt}").write_text(run(directory, command, "--emit", fmt))
    graph = json.loads(run(directory, command, "--emit", "ir"))
    meta = json.loads((work/"design.netmap").read_bytes())
    timing = json.loads((work/"design.timing").read_bytes())
    verified = json.loads(run(directory, command, "--verify-map", work/"design.netmap",
                              "--verify-rtlil", work/"design.rtlil"))
    require(verified == dict(ok=True, top=meta["top"], verified=["map", "rtlil"])
            and timing == meta["timing"], "E_STALE_MAP", "different RTLIL, map or timing snapshot")
    if sources:
        require(meta["sources"] == {p: row.sha256 for p, row in sources.items()},
                "E_CHANGED", "import graph differs from netmap")
    if project:
        images = {k: digest(p) for k, p in project.images.items()}
        require(images_match(graph, meta.get("images", {}), images),
                "E_CHANGED", "image data differs from netmap")
        check_boundaries(project, graph)
        require(meta["top"] == project.top, "E_TOP", f"expected {project.top}, got {meta['top']}")
    constraints = lower(meta, graph, tool)
    (work/"design.sdc").write_text(constraints.sdc)
    if args.check_sdc:
        require(args.check_sdc.read_bytes() == constraints.sdc.encode(), "E_SDC",
                f"{args.check_sdc}: expected the exact generated constraints")
    report = dict(format="xumi-opensta-v1", top=meta["top"], parameters=timing["parameters"],
                  tools=dict(xumi=compiler_info), target=lock, project=records if project else None,
                  sources=meta["sources"], timing_files=meta["timing_files"],
                  clock=constraints.clock, waveform_ns=constraints.waveform,
                  status="not_run", vivado="not_run")
    if args.package:
        report["extension"] = resolve_extensions([args.package], base=args.package).lock()
    if project and images:
        report.update(image_files=project.image_paths(), images=images)
    if libraries:
        report.update(libraries=libraries, bindings=list(sources.bindings))
    return report, constraints, meta


def analyze(args, work, report, constraints, meta):
    corners = args.corner or list(LIBRARIES)
    require(len(corners) == len(set(corners)), "E_CORNER", "duplicate corner")
    tools = report["tools"]
    for name, flag in (("yosys", "-V"), ("yosys-abc", None), ("sta", "-version")):
        path = shutil.which(name)
        require(path, "E_TOOL", f"missing {name} in PATH")
        tools[name] = dict(sha256=digest(Path(path)))
        if flag:
            tools[name]["version"] = run(work, [name], flag).strip()
    require(tools["sta"]["version"] == "2.0.17", "E_TOOLCHAIN", f"got {tools['sta']['version']}")
    models = {}
    for corner in sorted({TYPICAL, *corners}):
        file = args.liberty/f"{LIBRARY_PREFIX}{corner}.lib"
        require(file.is_file(), "E_MODEL", f"missing {file}")
        models[corner] = file.read_bytes()
        require(sha256(models[corner]).hexdigest() == LIBRARIES[corner],
                "E_CORNER", f"wrong revision or corner: {file}")
    (work/"map.lib").write_bytes(models[TYPICAL])
    # Yosys state affected by a diagnostic write can change the mapped circuit.
    (work/"raw.ys").write_text(mapping.read_design(meta["top"]) + "write_json raw.json\n")
    run(work, ["yosys"], "-s", "raw.ys")
    (work/"map.ys").write_text(mapping.script(meta["top"]))
    run(work, ["yosys"], "-s", "map.ys")
    pairs, resources = mapping.inspect(work, meta, constraints)
    report.update(map_corner=TYPICAL, liberty={k: LIBRARIES[k] for k in models},
                  resources=resources, corners=corners)
    inputs = [report, digest(work/"mapped.v"), digest(work/"design.sdc"), digest(work/"design.netmap")]
    clocks = {constraints.clock: dict(zip(("period", "rising", "falling"), constraints.waveform))}
    ports = {pin: dict(direction=direction, clock=constraints.clock, **delays)
             for pin, (direction, delays) in constraints.delays.items()}
    views = {}
    for corner in corners:
        (work/"view.lib").write_bytes(models[corner])
        token, program = opensta.program(meta["top"], constraints, pairs, [inputs, corner])
        (work/f"{corner}.tcl").write_text(program)
        log = run(work, ["sta"], "-no_init", "-no_splash", "-exit", f"{corner}.tcl")
        (work/f"{corner}.log").write_text(log)
        precise = (work/"precise.sdc").rename(work/f"{corner}.precise.sdc")
        readback.check(precise.read_text(), meta["top"], clocks, ports, settings(report["target"]))
        views[corner] = opensta.parse(log, token, corner, constraints, resources["aliases"], pairs)
    violated = any(view[mode]["violations"] for view in views.values() for mode in ("min", "max"))
    report.update(views=views, status="violated" if violated else "met")


def execute(args, work):
    report, constraints, meta = export(args, work)
    files = ["design.netmap", "design.rtlil", "design.timing", "design.sdc"]
    if not args.export_only:
        analyze(args, work, report, constraints, meta)
        files.extend(["mapped.v", "map.ys", "raw.ys", "raw.json", "cells.json"])
        for corner in report["corners"]:
            files.extend([f"{corner}.tcl", f"{corner}.log", f"{corner}.precise.sdc"])
    # A user edit may overlap external synthesis or timing analysis.
    root = Path.cwd()
    if report["project"] is not None:
        current = resolve(args.source, compiler=args.compiler)
        if current.dependencies or current.lockfile.exists():
            current.verify_lock()
        require(current.records() == report["project"] and
                (args.target is not None or current.target == report["target"]),
                "E_CHANGED", "project changed during analysis")
        root = current.manifest.parent
    require(all(digest(root / p) == sha for p, sha in report["sources"].items()),
            "E_CHANGED", "source changed during analysis")
    report["artifacts"] = {file: digest(work/file) for file in files}
    payload = encoded(report)
    if args.verify_report:
        path = args.verify_report
        require(path.is_file() and path.read_bytes() == payload, "E_STALE_REPORT",
                f"{path}: different inputs, tools, target, coverage or results")
        for name, expected in report["artifacts"].items():
            artifact = path.parent/name
            require(artifact.is_file() and digest(artifact) == expected, "E_STALE_REPORT",
                    f"{artifact}: missing or modified")
    else:
        args.out.mkdir(parents=True, exist_ok=True)
        require(not any(args.out.iterdir()), "E_OUTPUT", f"{args.out}: expected an empty output directory")
        for name in files:
            shutil.copyfile(work/name, args.out/name)
        (args.out/"report.json").write_bytes(payload)
    return report


def main(*, package=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="Xumi file or v1 project manifest")
    parser.add_argument("--target", type=Path, help="manifest with a [target] table")
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--lib", action="append", default=[])
    parser.add_argument("--library", action="append", default=[], metavar="KEY=PATH")
    parser.add_argument("--timing", action="append", default=[])
    parser.add_argument("-P", dest="params", action="append", default=[])
    parser.add_argument("--check-sdc", type=Path, help="compare bytes with canonical SDC, never execute input Tcl")
    parser.add_argument("--corner", choices=LIBRARIES, action="append", help="repeatable, default all")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--export-only", action="store_true", help="emit SDC without mapping or STA")
    mode.add_argument("--liberty", type=Path, help="directory of pinned SG13G2 models")
    output = parser.add_mutually_exclusive_group(required=True)
    output.add_argument("--out", type=Path, help="new or empty output directory")
    output.add_argument("--verify-report", type=Path, help="rebuild and compare report.json and artifacts")
    args = parser.parse_args()
    args.package = package
    if args.export_only and args.corner:
        parser.error("--corner requires --liberty")
    try:
        with TemporaryDirectory() as temporary:
            report = execute(args, Path(temporary).resolve())
        views = {c: {k: v for k, v in view.items() if k != "checks"}
                 for c, view in report.get("views", {}).items()}
        print(json.dumps(dict(status=report["status"], top=report["top"], views=views,
                              verified=bool(args.verify_report))))
        return 1 if report["status"] == "violated" else 0
    except (OSError, ValueError, TypeError, KeyError, ArithmeticError, subprocess.TimeoutExpired) as error:
        match = re.match(r"(E_[A-Z_]+): ", str(error))
        code = match[1] if match else getattr(error, "code", "E_TIMING")
        print(json.dumps(dict(status="error", code=code, error=str(error))), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
