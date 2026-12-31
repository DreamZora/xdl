"""Measure explicit two-clock synchronizer paths on a mapped SG13G2 netlist."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import tomllib

from xumi_tools.extensions import resolve as resolve_extensions
from xumi_tools.project import digest, encoded
from ..timing import LIBRARIES, TYPICAL, require
from ..timing.mapping import script
from ..timing.sg13g2 import LIBRARY_PREFIX
from . import model, sta


def run(*args, cwd=None):
    result = subprocess.run(args, cwd=cwd, timeout=180, text=True,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    require(not result.returncode, "E_TOOL", f"{args[0]} exited {result.returncode}: {result.stdout[-1200:]}")
    return result.stdout


def snapshot(args, work):
    compiler = args.compiler.resolve(strict=True)
    command = [compiler, args.source]
    for flag, items in (("--library", args.library), ("--lib", args.lib)):
        for item in items:
            command.extend([flag, item])
    sources = json.loads(run(*command, "--emit", "sources"))
    for flag, items in (("-P", args.params), ("--timing", args.timing)):
        for item in items:
            command.extend([flag, item])
    for fmt in ("ir", "netmap", "rtlil", "timing"):
        (work/f"design.{fmt}").write_text(run(*command, "--emit", fmt))
    meta = json.loads((work/"design.netmap").read_bytes())
    graph = json.loads((work/"design.ir").read_bytes())
    timing = json.loads((work/"design.timing").read_bytes())
    verified = json.loads(run(*command, "--verify-map", work/"design.netmap",
                              "--verify-rtlil", work/"design.rtlil"))
    files = {row["path"]: row["sha256"] for row in sources["files"]}
    require(sources["format"] == "xumi-sources-v1" and len(files) == len(sources["files"])
            and verified == dict(ok=True, top=meta["top"], verified=["map", "rtlil"])
            and timing == meta["timing"] and files == meta["sources"]
            and all(digest(Path(path)) == value for path, value in files.items()),
            "E_STALE", "different source, timing, map or hardware snapshot")
    tools = dict(xumi=dict(sha256=digest(compiler), version=run(compiler, "--version").strip()))
    for name, flag in (("yosys", "-V"), ("yosys-abc", None), ("sta", "-version")):
        path = shutil.which(name)
        require(path, "E_TOOL", f"missing {name} in PATH")
        tools[name] = dict(sha256=digest(Path(path)))
        if flag:
            tools[name]["version"] = run(name, flag).strip()
    require(tools["sta"]["version"] == "2.0.17", "E_TOOL", "expected OpenSTA 2.0.17")
    return meta, graph, sources, tools


def export(args, work):
    meta, graph, sources, tools = snapshot(args, work)
    timing = meta["timing"]
    relation = args.relation.read_bytes()
    spec = tomllib.loads(relation.decode())
    clocks = model.clocks(meta, spec)
    chains = model.chains(meta, graph, clocks, spec)
    return dict(format="xumi-clockpaths-v1", scope="two-stage synchronizers", top=meta["top"],
                parameters=timing["parameters"], sources=sources, timing_files=meta["timing_files"],
                unconstrained_io=timing["unconstrained_io"], relation=spec, relation_sha256=sha256(relation).hexdigest(),
                clocks=clocks, chains=chains,
                tools=tools, map_corner=TYPICAL, full_design="not_run", vivado="not_run")


def prepare(work, report, typical):
    top, spec = report["top"], report["relation"]
    (work/"map.lib").write_bytes(typical)
    (work/"map.ys").write_text(script(top))
    run("yosys", "-s", "map.ys", cwd=work)
    module = json.loads((work/"cells.json").read_bytes())["modules"][top]
    model.bind(module, report["chains"])
    wrapper = model.board(top, module, spec)
    (work/"board.v").write_text(wrapper)
    run("yosys", "-q", "-p", "read_verilog board.v; write_json board.json", cwd=work)
    parsed = json.loads((work/"board.json").read_bytes())["modules"]["XumiClockBoard"]
    model.verify_board(parsed, top, module["ports"], spec)
    text = sta.sdc(report["clocks"], report["chains"])
    (work/"design.sdc").write_text(text)


def analyze(args, work):
    report = export(args, work)
    if args.package:
        report["extension"] = resolve_extensions([args.package], base=args.package).lock()
    corners = args.corner or [TYPICAL]
    require(len(corners) == len(set(corners)), "E_MODEL", "duplicate corner")
    models = {}
    for corner in {TYPICAL, *corners}:
        path = args.liberty/f"{LIBRARY_PREFIX}{corner}.lib"
        require(path.is_file(), "E_MODEL", f"missing Liberty {path}")
        models[corner] = path.read_bytes()
        require(sha256(models[corner]).hexdigest() == LIBRARIES[corner],
                "E_MODEL", f"wrong Liberty content for {corner}")
    report["liberty"] = {c: LIBRARIES[c] for c in models}
    prepare(work, report, models[TYPICAL])
    files = ["design.ir", "design.netmap", "design.rtlil", "design.timing", "design.sdc",
             "map.ys", "cells.json", "mapped.v", "board.v", "board.json"]
    common = {name: digest(work/name) for name in files}
    clocks, chains = report["clocks"], report["chains"]
    views = {}
    for corner in corners:
        (work/"view.lib").write_bytes(models[corner])
        token, program = sta.program([report, common, corner], chains)
        (work/f"{corner}.tcl").write_text(program)
        log = run("sta", "-no_init", "-no_splash", "-exit", f"{corner}.tcl", cwd=work)
        (work/f"{corner}.log").write_text(log)
        effective = (work/"effective.sdc").rename(work/f"{corner}.sdc")
        points = sta.readback(log, effective.read_text(), token, corner, clocks, chains)
        waived = sum(p["status"] == "waived" for p in points)
        violations = sum(p["status"] == "VIOLATED" for p in points)
        views[corner] = dict(expected=len(points), waived=waived, observed=len(points)-waived,
                             violations=violations, token=token, points=points)
        files.extend([f"{corner}.tcl", f"{corner}.log", f"{corner}.sdc"])
    report["views"] = views
    unresolved = [] if report["relation"]["kind"] == "generated" else [
        row["first"] for row in chains if not row["waived"]]
    report["unresolved"] = unresolved
    report["status"] = ("violated" if any(view["violations"] for view in views.values())
                        else "unresolved" if unresolved else "checked")
    report["artifacts"] = {name: digest(work/name) for name in files}
    payload = encoded(report)
    if args.verify_report:
        path = args.verify_report
        require(path.is_file() and path.read_bytes() == payload, "E_STALE", f"stale report {path}")
        for file, expected in report["artifacts"].items():
            archived = path.parent/file
            require(archived.is_file() and digest(archived) == expected, "E_STALE", f"changed {archived}")
    else:
        args.out.mkdir(parents=True, exist_ok=True)
        require(not any(args.out.iterdir()), "E_OUTPUT", f"expected empty output directory: {args.out}")
        for name in files:
            shutil.copyfile(work/name, args.out/name)
        (args.out/"report.json").write_bytes(payload)
    return report


def main(*, package=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--library", action="append", default=[], metavar="KEY=FILE")
    parser.add_argument("--lib", action="append", default=[])
    parser.add_argument("--timing", action="append", default=[])
    parser.add_argument("-P", dest="params", action="append", default=[])
    parser.add_argument("--relation", type=Path, required=True, help="explicit clock relation TOML")
    parser.add_argument("--liberty", type=Path, required=True, help="pinned SG13G2 model directory")
    parser.add_argument("--corner", action="append", choices=LIBRARIES, help="repeatable, default typical")
    output = parser.add_mutually_exclusive_group(required=True)
    output.add_argument("--out", type=Path, help="new or empty output directory")
    output.add_argument("--verify-report", type=Path, help="rebuild and verify a saved report and artifacts")
    args = parser.parse_args()
    args.package = package
    try:
        with TemporaryDirectory() as tmp:
            report = analyze(args, Path(tmp).resolve())
        views = {k: {field: v[field] for field in ("expected", "observed", "waived", "violations")}
                 for k, v in report["views"].items()}
        print(json.dumps(dict(status=report["status"], top=report["top"], views=views,
                              scope=report["scope"], unresolved=report["unresolved"],
                              full_design=report["full_design"])))
        return {"checked": 0, "violated": 1, "unresolved": 3}[report["status"]]
    except (OSError, ValueError, KeyError, TypeError, ArithmeticError, subprocess.TimeoutExpired) as error:
        code = re.match(r"(E_[A-Z_]+): ", str(error))
        print(json.dumps(dict(status="error", code=code[1] if code else "E_CLOCKPATHS",
                              error=str(error))), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
