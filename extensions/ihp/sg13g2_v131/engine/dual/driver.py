"""Audit a complete mapped two-primary-clock project in three SG13G2 views."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import tomllib

from xumi_tools.extensions import resolve as extensions
from xumi_tools.project import digest, encoded
from xumi_tools.project.targets import resolve as target
from ..clockpaths.__main__ import run, snapshot
from ..timing import LIBRARIES, TYPICAL, mapping, require, settings
from ..timing.sg13g2 import LIBRARY_PREFIX
from . import endpoints, intent, report


def analyze(args, package, work):
    meta, graph, sources, tools = snapshot(args, work)
    relation = args.relation.read_bytes()
    spec = tomllib.loads(relation.decode())
    clocks, chains, ports = intent.resolve(meta, graph, spec)
    top = meta["top"]
    record = dict(format="xumi-dual-v2", top=top, relation=spec, relation_sha256=sha256(relation).hexdigest(),
                  clocks=clocks, chains=chains, ports=ports, sources=sources, timing_files=meta["timing_files"],
                  parameters=meta["timing"]["parameters"], tools=tools, map_corner=TYPICAL,
                  settings=settings(target(package/"target.toml").lock()), liberty=LIBRARIES,
                  extension=extensions([package], base=package).lock())
    libraries = {}
    for corner, checksum in LIBRARIES.items():
        path = args.liberty / f"{LIBRARY_PREFIX}{corner}.lib"
        require(path.is_file(), "E_MODEL", f"missing {corner} Liberty")
        libraries[corner] = path.read_bytes()
        require(sha256(libraries[corner]).hexdigest() == checksum, "E_MODEL", f"wrong {corner} library")
    (work/"map.lib").write_bytes(libraries[TYPICAL])
    (work/"map.ys").write_text(mapping.script(top))
    run("yosys", "-s", "map.ys", cwd=work)
    module = json.loads((work/"cells.json").read_bytes())["modules"][top]
    record["resources"], record["endpoint_inventory"] = endpoints.inspect(
        module, meta, graph, clocks, chains, ports)
    (work/"design.sdc").write_text(intent.sdc(record))
    common = {f: digest(work/f) for f in ("design.ir", "design.netmap", "design.timing", "design.rtlil",
                                         "map.ys", "cells.json", "mapped.v", "design.sdc")}
    files = common.copy()
    views = {}
    for corner, lib in libraries.items():
        (work/"view.lib").write_bytes(lib)
        token, program = report.program(record, corner, common)
        (work/f"{corner}.tcl").write_text(program)
        log = run("sta", "-no_init", "-no_splash", "-exit", f"{corner}.tcl", cwd=work)
        (work/f"{corner}.log").write_text(log)
        effective = (work/"effective.sdc").rename(work/f"{corner}.sdc")
        precise = (work/"precise.sdc").rename(work/f"{corner}.precise.sdc")
        views[corner] = report.parse(log, effective.read_text(), record, corner, token, precise.read_text())
        for suffix in ("tcl", "sdc", "precise.sdc", "log"):
            key = f"{corner}.{suffix}"
            files[key] = digest(work/key)
    unresolved = [] if spec["kind"] == "related" else [row["first"] for row in chains if not row["waived"]]
    status = ("unresolved" if unresolved else
              "violated" if any(v["violations"] for v in views.values()) else "met")
    require(all(digest(Path(row["path"])) == row["sha256"] for row in sources["files"])
            and all(digest(Path(row["file"])) == row["sha256"] for row in meta["timing_files"])
            and args.relation.read_bytes() == relation and digest(args.compiler) == tools["xumi"]["sha256"]
            and all(digest(work/f) == checksum for f, checksum in files.items()), "E_STALE", "input changed")
    record.update(artifacts=files, views=views, unresolved=unresolved, status=status,
                  scope="dynamic data pairs after reset, proven constants and unused inputs separate, ideal clocks",
                  checks=dict(reset="synchronous data only", ram="absent", clock_paths="ideal primary inputs",
                              recovery_removal="not_applicable", cdc_protocol="not_run", post_route="not_run"))
    payload = encoded(record)
    if args.verify_report:
        path = args.verify_report
        require(path.is_file() and path.read_bytes() == payload, "E_STALE", f"stale report {path}")
        for name, checksum in files.items():
            old = path.parent/name
            require(old.is_file() and digest(old) == checksum, "E_STALE", f"changed {old}")
    else:
        args.out.mkdir(parents=True, exist_ok=True)
        require(not any(args.out.iterdir()), "E_OUTPUT", f"expected empty directory {args.out}")
        for name in files:
            shutil.copyfile(work/name, args.out/name)
        (args.out/"report.json").write_bytes(payload)
    return record


def main(package):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("source", type=Path)
    cli.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    cli.add_argument("--library", action="append", default=[], metavar="KEY=FILE")
    cli.add_argument("--lib", action="append", default=[])
    cli.add_argument("--timing", action="append", default=[])
    cli.add_argument("-P", dest="params", action="append", default=[])
    cli.add_argument("--relation", type=Path, required=True)
    cli.add_argument("--liberty", type=Path, required=True)
    output = cli.add_mutually_exclusive_group(required=True)
    output.add_argument("--out", type=Path)
    output.add_argument("--verify-report", type=Path)
    args = cli.parse_args()
    try:
        with TemporaryDirectory() as folder:
            result = analyze(args, package, Path(folder))
        brief = {key: result[key] for key in ("top", "scope", "status", "unresolved")}
        brief["ports"] = result["endpoint_inventory"]["counts"]
        brief["views"] = {key: {k: v[k] for k in ("expected", "observed", "waived", "missing", "violations")}
                          for key, v in result["views"].items()}
        print(json.dumps(brief))
        return {"met": 0, "violated": 1, "unresolved": 3}[result["status"]]
    except (OSError, ValueError, KeyError, IndexError, TypeError, ArithmeticError, subprocess.TimeoutExpired) as error:
        code = str(error).partition(":")[0]
        print(json.dumps(dict(status="error", code=code if code.startswith("E_") else "E_DUAL",
                              error=str(error))), file=sys.stderr)
        return 2
