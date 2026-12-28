"""Run fixed SG13 layouts from both XDL revisions or audit recorded files offline."""
import argparse
import gzip
import json
from pathlib import Path
import re

from ..stage82patch.check import digest, require, write
from ..stage82t2.__main__ import build, validate, run
from . import HERE, REF, SCENARIOS, audit, constraints, without_clock


def collect(work):
    names = ["graph.json", "mapped.v", "route.log", "route.drc", "base.sdc", "tight.sdc",
             "routed.def", "routed.v", "routed.spef", "partial.spef", "normal.txt"]
    if work.name.endswith("modified"):
        names.append("compat.txt")
    for case in SCENARIOS:
        names.append(case+".log")
        names.extend(case+"."+mode+"."+ext for mode in ("min", "max") for ext in ("json", "rpt"))
    files = {name: (work/name).read_text() for name in names}
    for name in names:
        if name.endswith(".log"):
            files[name] = re.sub(r"/[^\n]*?/pdk/", "pdk/", files[name])
        if name.endswith(".spef"):
            files[name] = re.sub(r"^\*DATE .+$", '*DATE "removed"', files[name], flags=re.M)
    return files


def archive(root, compiler, records):
    data = {phase: audit(records[phase], phase) for phase in REF["phases"]}
    raw = root/"evidence.json.gz"
    raw.write_bytes(gzip.compress(json.dumps(records, sort_keys=True, separators=(",", ":")).encode(), mtime=0))
    write(root/"results.json", dict(compiler=compiler, bundle=digest(HERE/"inputs.sha256"),
                                    evidence=digest(raw), phases=data))


def check(root):
    result = json.loads((root/"results.json").read_bytes())
    raw = root/"evidence.json.gz"
    require(result["evidence"] == digest(raw) and result["bundle"] == digest(HERE/"inputs.sha256"),
            "changed evidence")
    records = json.loads(gzip.decompress(raw.read_bytes()))
    require(set(records) == set(REF["phases"]) and
            {k: audit(v, k) for k, v in records.items()} == result["phases"], "wrong report")
    return result["phases"]


def openroad(work, bundle, label, script, *env):
    run(work, label, "env", "XDL_TEST_PDK="+str(bundle/"pdk"), *env, bundle/"tools/usr/bin/openroad",
        "-no_init", "-threads", "1", "-exit", HERE/script)


def physical(work, phase, exe, bundle):
    work.mkdir(parents=True)
    libs = {k.split("_")[0]: bundle/"pdk/lib"/f"sg13g2_stdcell_{k}.lib" for k in REF["identity"]["libraries"]}
    graph, info = build(work, exe, phase, libs["typ"])
    require(all(REF["phases"][phase][k] == v for k, v in info.items()), "different mapping")
    write(work/"graph.json", graph)
    run(work, "tie.log", "yosys", "-p",
        "read_liberty -lib map.lib; read_verilog mapped.v; hierarchy -top PatchTop; "
        "hilomap -hicell sg13g2_tiehi L_HI -locell sg13g2_tielo L_LO; clean; "
        "write_verilog -noattr -noexpr -simple-lhs tied.v")
    for tag, period in (("base", 10), ("tight", 1)):
        (work/(tag+".sdc")).write_text(constraints(graph, period))
    openroad(work, bundle, "route.log", "route.tcl")
    (work/"partial.spef").write_text(without_clock((work/"routed.spef").read_text()))
    for tag in SCENARIOS:
        openroad(work, bundle, tag+".log", "sta.tcl", "XDL_TEST_LIB="+str(libs.get(tag, libs["typ"])),
                 "XDL_TEST_RUN="+tag, "XDL_TEST_SDC="+("tight.sdc" if tag == "tight" else "base.sdc"))
    run(work, "compile-route.log", "iverilog", "-g2005", "-s", "bench", "-o", "sim",
        "cells.v", "routed.v", "bench.v")
    modified = phase == "modified"
    for off in ((False, True) if modified else (False,)):
        validate(work, modified, off)
    return collect(work)


def main():
    parser = argparse.ArgumentParser(allow_abbrev=False)
    for name in ("compiler", "bundle", "out"):
        parser.add_argument("--"+name, type=Path)
    parser.add_argument("--compare", action="store_true")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if args.check:
        if args.compiler or args.bundle or args.out or args.compare:
            parser.error("--check verifies only the published archive")
        results = check(HERE)
    else:
        if not (args.compiler and args.bundle and args.out):
            parser.error("supply --compiler, --bundle, --out")
        exe, bundle, root = (p.resolve() for p in (args.compiler, args.bundle, args.out))
        signature = digest(exe)
        root.mkdir(parents=True)
        for line in (HERE/"inputs.sha256").read_text().splitlines():
            expected, name = line.split()
            require(digest(bundle/name) == expected, name)
        records = {k: physical(root/k, k, exe, bundle) for k in REF["phases"]}
        require(signature == digest(exe), "compiler changed")
        archive(root, signature, records)
        results = check(root)
        if args.compare:
            require(results == check(HERE), "different layout, annotation or timing")
    for phase, data in results.items():
        print(phase, data["nets"], "signal nets, fully annotated, router DRC 0",
              "unsupported enclosure entries:", len(data["unsupported"]))


if __name__ == "__main__":
    main()
