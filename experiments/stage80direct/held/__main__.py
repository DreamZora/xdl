"""Run the registered three-way replay. Optional follow-up records are kept separately."""
import argparse
import gzip
import json
from pathlib import Path
import platform
from shutil import copytree
import subprocess
import sys
from tempfile import TemporaryDirectory

from ...stage78lang.replay import call, digest, fingerprint, require
from ...stage80extend import FORMATS
from ...stage80select.__main__ import identify
from .. import BASE, ORIGINAL, prepare_snapshot
from . import EDGES, INPUTS, MANIFEST, ORACLE, ROWS, bits, compare, drafts, judge, software
from .structure import netlist, structure


def bench():
    text = ["module bench;"]
    for kind, pins in (("reg", INPUTS), ("wire", judge.WIDTH)):
        text += [f"  {kind} [{w-1}:0] {p};" for p, w in pins.items()]
    ports = ", ".join(f".{p}({p})" for p in (*INPUTS, *judge.WIDTH))
    text += [f"  Exposure dut({ports});", "  initial begin", "    clk = 0; #1;"]
    fmt = " ".join("%b" for _ in judge.WIDTH)
    for row in ROWS:
        text.append("    "+" ".join(f"{p} = {w}'d{row[p]};" for p, w in INPUTS.items() if p != "clk"))
        text.append(f"    #1; clk = {row['clk']}; #1;")
        text.append(f'    $display("{fmt}", {", ".join(judge.WIDTH)});')
    return "\n".join(text+["  end", "endmodule", ""])


def hardware(work, cmd, fmt):
    src = "dut."+fmt
    path = work/src
    path.write_text(call(work, *cmd, "--emit", fmt, "--no-source-comments"))
    sv = fmt == "sv"
    if fmt in ("sv", "v"):
        call(work, "iverilog", "-g2012" if sv else "-g2005", "-s", "Exposure", "-tnull", src)
    call(work, "yosys", "-q", "-p",
         f"{FORMATS[fmt]} {src}; hierarchy -check -top Exposure; proc; check -assert; "
         "write_verilog -noattr raw.v; synth -flatten -noabc; check -assert; scc -expect 0; "
         "write_json cells.json; write_verilog -noattr mapped.v")
    cost = netlist(json.loads((work/"cells.json").read_bytes())["modules"]["Exposure"])
    result = dict(cost=cost, sha256=digest(path), size=path.stat().st_size)
    for phase, source in (("pre", src if fmt in ("sv", "v") else "raw.v"), ("post", "mapped.v")):
        flag = "-g2012" if source.endswith(".sv") else "-g2005"
        call(work, "iverilog", flag, "-s", "bench", "-o", "sim", source, "bench.v")
        result[phase] = call(work, "vvp", "sim")
    return result


def traces(record):
    logs = {"events": software(record["events"], record["orc"])}
    for fmt in FORMATS:
        for stage in ("pre", "post"):
            logs[f"{fmt}.{stage}"] = record["hardware"][fmt][stage]
    return logs


def results(record, fault):
    return {key: compare(log, fault) for key, log in traces(record).items()}


def validate(arm, fault, record):
    logs = traces(record)
    require(results(record, fault) == record["differences"], (arm, fault))
    # Preserve both Xs measured on the RC2 follow-up. Check all bits and events,
    # including views where synthesis or the direct gates recover these two bits.
    if arm.endswith(".rc2"):
        expected = [" ".join(bits(row[p], w) for p, w in judge.WIDTH.items()) for row in ORACLE]
        for key, log in logs.items():
            rows = expected.copy()
            if arm == "select.rc2" or key in ("events", "sv.pre", "v.pre", "rtlil.pre"):
                for i in (0, 2):
                    rows[i] = rows[i][:-1]+"x"
            require(log.splitlines() == rows, (arm, key))
    else:
        for key, log in logs.items():
            require(record["differences"][key]["matched"] and log == logs["events"],
                    (arm, fault, key, record["differences"][key]))


def follow_up(text, variant):
    """Outside the seal. Consume valid on both instances in the original control path."""
    test = "current.valid & duration.valid" if variant == "select" else "light.valid & exposure.valid"
    pulse = "        let pulse = fire & ok\n"
    old = "        let ok = band != 3\n"+pulse
    anchor = "        next lp"
    require(text.count(old) == text.count(anchor) == 1, variant)
    return text.replace(old, "").replace(anchor, f"        let ok = {test}\n"+pulse+anchor)


def run(compiler, orc, variant, text, supplement=False, original=False):
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        path = work/"Exposure.xdl"
        if original:
            copytree(compiler.parent/"stdlib", work/"lib")
            hashes = BASE
        else:
            hashes = prepare_snapshot(ORIGINAL, work/"lib")
        args = [] if variant == "explicit" else ["--library", "std.coding=lib/std/coding.xdl"]
        cmd = [compiler, path.name, *args]
        path.write_text(text)
        sources = json.loads(call(work, *cmd, "--emit", "sources"))
        ir = json.loads(call(work, *cmd, "--emit", "ir"))
        graph = structure(variant, ir, sources, hashes, digest(path), supplement, original)
        data = dict(graph=graph, source=text, cases={})
        if not supplement:
            data["judge"] = call(work, sys.executable, "-B", judge.__file__, "--compiler", compiler,
                                 "--source", path.name, *args)
        (work/"bench.v").write_text(bench())
        for file, rows in [("events", ROWS), ("edges", [{p: v for p, v in ROWS[n].items()
                                                          if p != "clk"} for n in EDGES])]:
            (work/file).write_text("".join(json.dumps(dict(inputs=row))+"\n" for row in rows))
        faults = () if supplement else judge.FAULTS
        for fault in ("normal", *faults):
            path.write_text(text if fault == "normal" else judge.inject(text, fault))
            record = dict(source=digest(path),
                          events=call(work, *cmd, "--events", "events", "--known-bits"),
                          orc=call(work, orc, *cmd[1:], "--sim", "edges", "--engine", "orc"),
                          hardware={fmt: hardware(work, cmd, fmt) for fmt in FORMATS})
            record["differences"] = results(record, fault)
            data["cases"][fault] = record
        return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--orc", type=Path, required=True)
    parser.add_argument("--supplement", action="store_true")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    compiler, orc = args.compiler.resolve(), args.orc.resolve()
    meta = identify(compiler, orc)
    meta["python"] = platform.python_version()
    for tool, flag in ((compiler, "--version"), (orc, "--version"), ("iverilog", "-V"),
                       ("vvp", "-V"), ("yosys", "-V")):
        r = subprocess.run([tool, flag], check=True, timeout=10, text=True, capture_output=True)
        label = "static" if tool == compiler else "jit" if tool == orc else tool
        meta[label] = (r.stdout or r.stderr).splitlines()[0]
    data = dict(tools=meta, seal=MANIFEST, vectors=fingerprint(ROWS), oracle=fingerprint(ORACLE),
                bench=fingerprint(bench()), runs={})
    for variant, text in drafts().items():
        if args.supplement:
            if variant == "explicit":
                continue
            for root in ("rc2", "direct"):
                data["runs"][variant+"."+root] = run(
                    compiler, orc, variant, follow_up(text, variant), True, root == "rc2")
        else:
            data["runs"][variant] = run(compiler, orc, variant, text)
    with args.out.open("xb") as output:
        output.write(gzip.compress(json.dumps(data, sort_keys=True).encode(), mtime=0))
    for arm, record in data["runs"].items():
        for fault, case in record["cases"].items():
            validate(arm, fault, case)
        print(arm, len(record["cases"]), "cases checked")


if __name__ == "__main__":
    main()
