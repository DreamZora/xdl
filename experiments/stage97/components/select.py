"""Exhaust unknown indices; compare old limits, both engines and four real outputs."""
import argparse
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from ...stage13.hardware import logic
from ...stage78lang import require, word
from ...stage78lang.replay import bench, call
from ...stage80select import HERE as OLD, Case, unpack
from ...stage80select.faults import SOURCES
from ...stage80select.parameterized import ALL
from . import BASE, FORMATS, LIB, ROOT, compile_xumi

POINTS = (*ALL, Case(17, 6), Case(3, 65), Case(65), Case(129))
NEW = {"XMux": "mux", "XOneHotDecode": "one_hot_decode"}


def migrate(text, key):
    for name, exported in NEW.items():
        text = text.replace("C." + name, "coding." + exported)
    return text.replace("import std.coding as C", "import " + key + ".coding")


def engine(work, exe, args, known, engine, widest):
    cmd = [exe, *args, "--engine", engine, "--sim", "known.jsonl"]
    if engine == "orc" and widest > 128:
        msg = compile_xumi(work, *cmd, error="E_TARGET:")
        require("LLVM ORC supports values up to 128 bits" in msg, msg)
        return "E_TARGET"
    actual = list(map(json.loads, compile_xumi(work, *cmd).splitlines()))
    require(actual.pop() == dict(status="ok", samples=len(known), checked=len(known),
                                 engine=engine), cmd)
    for i, (obs, row) in enumerate(zip(actual, known, strict=True), 1):
        require(obs == dict(sample=i, before=None, after=row["expect"]), obs)
    return "ok"


def cold(work, compiler, args, case, rows):
    path = work / "masked.jsonl"
    path.write_text("".join(json.dumps(dict(inputs=dict(clk=0, rst=0,
                    payload=int(bits.replace("x", "0"), 2),
                    mask=int("".join("1" if b == "x" else "0" for b in bits), 2)))) + "\n"
                            for bits, _ in rows))
    raw = compile_xumi(work, compiler, "Cold" + args[0], *args[1:], "--events", path, "--known-bits")
    events = list(map(json.loads, raw.splitlines()))
    require(events.pop() == dict(status="ok", events=len(rows), checked=0, engine="interpreter"), args)
    for i, (record, (bits, expect)) in enumerate(zip(events, rows, strict=True), 1):
        require(record["event"] == i and set(record["after"]) == set(case.outputs), record)
        observed = ""
        for pin, width in case.outputs.items():
            item = record["after"][pin]
            require(0 <= item["value"] <= item["known"] < 1 << width and
                    item["value"] & ~item["known"] == 0, item)
            observed += "".join(x if m == "1" else "x" for x, m in
                                zip(word(item["value"], width), word(item["known"], width)))
        require(observed == expect, (case.key, bits, i, observed, expect))


def outputs(work, cmd, case, rows):
    (work / "rows.txt").write_text("".join(bits + "\n" for bits, _ in rows))
    (work / "bench.v").write_text(bench(case.inputs, case.outputs, case.name, len(rows)))
    result = {}
    for fmt, read in FORMATS.items():
        source = "dut." + fmt
        (work / source).write_text(compile_xumi(work, *cmd, "--emit", fmt))
        if fmt in ("v", "sv"):
            call(work, "iverilog", "-g2012" if fmt == "sv" else "-g2005", "-tnull", source)
        call(work, "yosys", "-q", "-p", f"{read} {source}; hierarchy -check -top {case.name}; "
             "proc; check -assert; write_verilog -noattr raw.v; synth -flatten -noabc; "
             "check -assert; scc -expect 0; write_json cells.json; write_verilog -noattr mapped.v")
        cost = logic(json.loads((work / "cells.json").read_text())["modules"][case.name])
        require(not cost["flops"], (case.key, fmt, cost))
        result[fmt] = cost
        for rtl in (source if fmt in ("sv", "v") else "raw.v", "mapped.v"):
            call(work, "iverilog", "-g2012" if rtl.endswith(".sv") else "-g2005",
                 "-s", "bench", "-o", "sim", rtl, "bench.v")
            trace = call(work, "vvp", "sim").splitlines()
            for i, (line, (bits, want)) in enumerate(zip(trace, rows, strict=True), 1):
                observed = "".join(line.split())
                require(observed == want, (case.key, fmt, rtl, i, bits, observed, want))
    return result


def faults(work, compiler, args, case, src):
    name = "data_out" if case.w else "one_hot"
    data = "110010" if case.w else ""
    rows = [data + s for s in ("01", "00", "10", "11")]
    (work / "fault.jsonl").write_text("".join(json.dumps(dict(inputs=unpack(case.inputs, bits),
               expect=unpack(case.outputs, case.expect(bits)))) + "\n" for bits in rows))
    cmd = [compiler, *args, "--sim", "fault.jsonl"]
    errors = {}
    for tag, old, new, pin, first in [
            ("force", "drive valid = pick.valid", "drive valid = 1", "valid", 4),
            ("swap", "index = index", "index = index == 1 ? index : index ^ 2", name, 2)]:
        require(src.count(old) == 1, old)
        (work / args[0]).write_text(src.replace(old, new))
        marker = f"E_MISMATCH: sample {first} phase=after signal={pin} "
        errors[tag] = compile_xumi(work, *cmd, error=marker).strip()
        (work / args[0]).write_text(src)
        require(json.loads(compile_xumi(work, *cmd).splitlines()[-1])["checked"] == 4, cmd)
    return errors


def point(work, compiler, jit, key, lib, case):
    src = SOURCES[case.name]
    path = work / src.name
    args = [src.name, "--library-root", lib]
    for p, value in case.params.items():
        args += ["-P", f"{p}={value}"]
    if case.n > (16 if case.w else 64):
        path.write_text(src.read_text())
        compile_xumi(work, compiler, src.name, "--library-root", BASE,
                    *args[3:], "--emit", "ir", error="E_CONSTRAINT")
    text = migrate(src.read_text(), key)
    path.write_text(text)
    cold_name = "Cold" + src.name
    (work / cold_name).write_text(migrate((OLD / cold_name).read_text(), key))
    definitions = json.loads(compile_xumi(work, compiler, *args, "--emit", "ir"))["definitions"]
    inst = definitions[definitions[case.name]["instances"]["pick"]["definition"]]
    sub = definitions[inst["instances"]["check"]["definition"]]
    require(inst["parameters"] == case.params and sub["parameters"] == {"N": case.n} and
            Path(sub["source"]) == lib / key / "index_valid.xum", inst["source"])
    widest = max(node["width"] for unit in definitions.values() for node in unit["nodes"])
    rows = [(bits, case.expect(bits)) for bits in case.inputs_text()]
    known = [dict(inputs=unpack(case.inputs, b), expect=unpack(case.outputs, want))
             for b, want in rows if "x" not in b]
    (work / "known.jsonl").write_text("".join(json.dumps(r) + "\n" for r in known))
    result = dict(rows=len(rows), known=len(known), invalid=sum(not r["expect"]["valid"] for r in known),
                  widest=widest, nodes=sum(len(d["nodes"]) for d in definitions.values()))
    for mode, exe in (("interpreter", compiler), ("orc", jit)):
        result[mode] = engine(work, exe, args, known, mode, widest)
    cold(work, compiler, args, case, rows)
    result["cost"] = outputs(work, [compiler, *args], case, rows)
    if case in (Case(3, 2), Case(3)):
        result["faults"] = faults(work, compiler, args, case, text)
    return result


def protection(work, compiler, key, lib):
    private = work / "Private.xum"
    private.write_text(f"""import {key}.coding
module Private(in idx: uint[2], out ok: bit) {{
    inst probe = coding.index_valid(index = idx)
    drive ok = probe.valid
}}
""")
    for args, code in [([], "E_IMPORT"), (["--library-root", lib], "E_VISIBILITY")]:
        compile_xumi(work, compiler, private.name, *args, "--emit", "ir", error=code)
    for top, assignments in [("Select", ("W=0", "N=0")), ("Decode", ("N=0",))]:
        entry = SOURCES[top]
        (work / entry.name).write_text(migrate(entry.read_text(), key))
        for p in assignments:
            compile_xumi(work, compiler, entry.name, "--library-root", lib, "-P", p, "--emit",
                        "signature", error="E_PARAM")
    info = subprocess.run([compiler, "Select.xum", "--library-root", lib, "-P", "N=18", "--emit",
                           "signature"], cwd=work, text=True, capture_output=True, check=True, timeout=30)
    require("NOTICE N_UNVERIFIED_PARAMS" in info.stderr and "Select.pick" in info.stderr, info.stderr)


def options():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=ROOT / "target/release/xumi")
    parser.add_argument("--jit", type=Path, default=ROOT / "target/stage92/finalorc/release/xumi")
    parser.add_argument("--standard", type=Path, help="replay with an explicitly selected std.coding root")
    args = parser.parse_args()
    return (args.compiler.resolve(), args.jit.resolve(), "std" if args.standard else "trial",
            args.standard.resolve() if args.standard else LIB)


if __name__ == "__main__":
    cmd = options()
    with TemporaryDirectory() as tmp:
        protection(Path(tmp), cmd[0], *cmd[2:])
        result = {case.key: point(Path(tmp), *cmd, case) for case in POINTS}
    print(json.dumps(result, sort_keys=True, indent=2))
