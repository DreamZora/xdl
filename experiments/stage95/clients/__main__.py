"""Replay all caller variants, comparing the same pins before and after synthesis."""

import argparse
import json
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

from experiments.evidence_output import new_report, save_report
from ...stage13.hardware import logic
from ...stage7a.runner import check_ports
from ...stage78lang.replay import call, require
from ...stage92.mask.clients import pack, testbench
from ...stage92.mask.replay import FORMATS, simulate
from ...stage94 import spec
from . import admission, circuits
from .circuits import HERE

ARCHIVE = HERE / "results.json"


def compile_xumi(work, cmd, *options):
    proc = subprocess.run([*cmd, *options], cwd=work, capture_output=True, text=True, timeout=90)
    require(proc.returncode == 0, (cmd, options, proc.stderr[:600]))
    notices = proc.stderr.splitlines()
    require(len(notices) == int("--library-root" in cmd) and
            all("NOTICE N_UNVERIFIED_PARAMS: std.bits.select_range " in s for s in notices), notices)
    return proc.stdout


def check_map(work, cmd, top, root, shape):
    defs = json.loads(compile_xumi(work, cmd, "--emit", "map"))["definitions"]
    instances = defs[top]["instances"]
    if "--library-root" not in cmd:
        require(not instances, instances)
        return
    rows, cols = shape
    expected = {f"pick$gen${r}" for r in range(rows)} if cols else {"window"}
    require(set(instances) == expected, (top, instances))
    for item in instances.values():
        child = defs[item["definition"]]
        require(child["source"] == str(root / "std/select_range.xum"), child["source"])
        require(item["pins"]["offset"]["references"] == ["offset"], item)


def interpreter(work, cmd, rows, edges):
    # Use explicit clock events for the reset-none domain. No state before first reset.
    vectors = [dict(inputs=dict(row["inputs"], clk=clk) if edges else row["inputs"])
               for row in rows for clk in ((0, 1) if edges else (None,))]
    (work / "vectors.jsonl").write_text("".join(json.dumps(v) + "\n" for v in vectors))
    mode, unit = ("--events", "event") if edges else ("--sim", "sample")
    text = compile_xumi(work, cmd, mode, "vectors.jsonl", "--batch-size", "128")
    trace = [json.loads(line) for line in text.splitlines()]
    require(trace.pop() == {"status": "ok", "engine": "interpreter", "checked": 0,
                            unit + "s": len(vectors)}, "incomplete interpreter replay")
    require([row[unit] for row in trace] == list(range(1, len(vectors)+1)), "unexpected sample order")
    return [row["after"] for row in trace[int(edges):]]


def hardware(work, cmd, top, fmt, inputs, outputs):
    path = "dut." + fmt
    (work / path).write_text(compile_xumi(work, cmd, "--emit", fmt))
    script = (f"{FORMATS[fmt]} {path}; hierarchy -check -top {top}; proc; check -assert; "
              "write_verilog -noattr raw.v; synth -flatten -noabc; scc -expect 0; check -assert; "
              "write_verilog -noattr mapped.v; write_json generic.json")
    call(work, "yosys", "-q", "-p", script)
    generic = json.loads((work / "generic.json").read_text())["modules"][top]
    check_ports(generic, inputs, outputs)
    paths = [path if fmt in ("v", "sv") else "raw.v", "mapped.v"]
    return logic(generic), paths


def compare(work, cmd, top, rows, pins, *, fault=False):
    inputs, outputs = pins
    edges = "clk" in inputs
    observed = interpreter(work, cmd, rows, edges)
    expected = [(i, phase, row[phase]) for i, row in enumerate(rows, 1)
                for phase in ("before", "expect") if phase in row]
    first = None
    for (i, phase, want), got in zip(expected, observed, strict=True):
        if got != want:
            delta = {k: [want[k], got[k]] for k in outputs if want[k] != got[k]}
            first = dict(sample=i, phase=phase, expected_actual=delta)
            break
    require((first is not None) == fault, (top, "unexpected first mismatch", first))

    # Oracle for correct designs; for injected bugs compare every path's first witness.
    costs = {}
    for fmt in FORMATS:
        costs[fmt], paths = hardware(work, cmd, top, fmt, inputs, outputs)
        for path in paths:
            log = simulate(work, path, top)
            for index, ((i, phase, want), line) in enumerate(zip(expected, log, strict=True)):
                if line.split() == pack(want, outputs):
                    continue
                require(fault and first and (i, phase) == (first["sample"], first["phase"])
                        and line.split() == pack(observed[index], outputs),
                        (top, fmt, path, i, phase, want, line))
                break
            else:
                require(not fault, (fmt, path, "missed fault"))
    return first if fault else costs


def run(work, exe, root, key):
    if key in spec.ARRAY:
        shape = spec.ARRAY[key]
        top, pins, variants = "Trial", spec.ports(key), circuits.arrays()
        opts = ["-P", f"R={shape[0]}", "-P", f"C={shape[1]}"]
        rows = [dict(inputs=ins, expect=expected) for ins, _, expected in spec.cases(key)]
    else:
        shape, opts = (0, 0), []
        top, pins = "Admission", (admission.INPUTS, admission.OUTPUTS)
        variants, rows = circuits.admissions(), list(admission.rows())
    source = work / (top + ".xum")
    cmd = [exe, source.name, *opts]
    lib = ["--library-root", root]
    result = dict(samples=len(rows), observations=sum(1 + ("before" in row) for row in rows),
                  variants={}, faults={})
    if top == "Admission":
        result["coverage"] = admission.coverage(rows)
    (work / "rows.txt").write_text("".join("".join(pack(r["inputs"], pins[0]))+"\n" for r in rows))
    (work / "bench.v").write_text(testbench(*pins, top, rows))
    for label, text in variants:
        source.write_text(text)
        args = cmd + lib if text.startswith("import") else cmd
        check_map(work, args, top, root, shape)
        result["variants"][label] = compare(work, args, top, rows, pins)
    for label, text in circuits.faults(top):
        source.write_text(text)
        result["faults"][label] = compare(work, cmd + lib, top, rows, pins, fault=True)

    text, field = circuits.invalid(top)
    source.write_text(text)
    message = call(work, *cmd, *lib, "--emit", "sv", fails=True)
    pos = re.search(r":(\d+):(\d+): E_SYNTAX:", message)
    require(pos and "Bind the result with let" in message, message)
    line, col = map(int, pos.groups())
    require(text.splitlines()[line-1][col-1:].startswith("." + field), message)
    require(message.startswith(source.name + ":"), message)
    result["direct_field"] = message
    return result


def archived_fields(entry):
    """Compare the original diagnostic including position under its archived filename."""
    return dict(entry, direct_field=entry["direct_field"].replace(".xum:", ".xdl:", 1))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    p.add_argument("--library-root", type=Path, default=HERE.parent / "range/lib")
    p.add_argument("--write", type=new_report, metavar="NEW_FILE")
    args = p.parse_args()
    results = {}
    for key in (*spec.ARRAY, "admission"):
        with TemporaryDirectory() as tmp:
            entry = run(Path(tmp), args.compiler.resolve(strict=True), args.library_root.resolve(strict=True), key)
        results[key] = entry
        print(key, entry["observations"], "observations per variant", entry["faults"], flush=True)
    if args.write:
        save_report(args.write, json.dumps(results, sort_keys=True, indent=2) + "\n")
    else:
        observed = {k: archived_fields(entry) for k, entry in results.items()}
        require(observed == json.loads(ARCHIVE.read_text()), "caller evidence differs from archive")


if __name__ == "__main__":
    main()
