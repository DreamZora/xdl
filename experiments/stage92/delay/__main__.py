"""Replay enabled-edge delay cases, including input faults, across nine paths."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace as edit_case
import json
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

from experiments.stage13.hardware import logic
from experiments.stage7a.runner import check_ports
from experiments.stage62mul.__main__ import inventory
from experiments.stage78lang.replay import bench, call, compare, digest, fingerprint, require
from experiments.stage91.widths.cost import FORMATS, run_xdl
from . import HERE, LIBRARY, REPORT, ROOT, cases, replace, word


def coverage(case):
    return dict(events=len(case.rows), counts=case.counts, params=case.params, vectors=fingerprint(case.rows),
                caller=fingerprint(case.source), deps={p.name: digest(p) for p in case.deps},
                caller_lines=sum(bool(s.strip()) and not s.lstrip().startswith("//")
                                 for s in case.source.splitlines()), notice=case.notice)


def mutation(case):
    if case.name == "probe-8-2":
        return "advance = advance", "advance = valid_in"
    if case.name == "frame-packed-4":
        return "advance = advance", "advance = 1"
    if case.name == "sort-packed":
        return "N = 3", "N = 2"


def error_cases(exe, library):
    errors = {}
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        path = work / "Probe.xdl"
        source = (HERE / "DelayProbe.xdl").read_text()
        for change, wanted, text in (
                ("unbound", "E_IMPORT", source),
                ("width", "E_PARAM", replace(source, "[W = W,", "[W = 0,")),
                ("depth", "E_PARAM", replace(source, "N = N]", "N = 0]")),
                ("advance", "E_TYPE", replace(source, "advance = advance", "advance = data_in"))):
            path.write_text(text)
            args = [] if change == "unbound" else ["--library-root", library]
            msg = call(work, exe, path.name, *args, "--emit", "ir", fails=True)
            require(wanted in msg and "NOTICE" not in msg, msg)
            errors[change] = msg.replace(str(library), "<root>")
    return errors


def span(text, at):
    return text[at["line"] - 1][at["column"] - 1:at["end_column"] - 1]


def mappings(work, cmd, case, library):
    source = library / "std/XDelay.xdl"
    data = json.loads(run_xdl(work, *cmd, "--emit", "map", notice=case.notice))
    require(data["sources"][str(source)] == digest(source), case.name)
    rtl = {fmt: run_xdl(work, *cmd, "--emit", fmt, notice=case.notice).splitlines() for fmt in ("sv", "v")}
    defs = data["definitions"]
    inputs = {"clk", "rst", "advance", "valid_in", "data_in"}
    outputs = {"valid_out", "data_out"}
    names = []
    for name, item in defs[case.top]["instances"].items():
        definition = defs[item["definition"]]
        if definition["source"] != str(source):
            continue
        names.append(name)
        stages = definition["signals"]["stages"]
        require(span(source.read_text().splitlines(), stages["source"]) == "stages", stages)
        require(set(item["pins"]) == inputs | outputs, item)
        for pin in inputs:
            info = item["pins"][pin]
            require(span(case.source.splitlines(), info["source"]) == pin, info)
        advance = span(case.source.splitlines(), item["pins"]["advance"]["actual"])
        require(advance == ("1" if case.top == "Sort8" else "advance"), item)
        for fmt, lines in rtl.items():
            require(span(lines, stages[fmt]) == "stages" and span(lines, item[fmt]) == name, item)
            for pin, info in item["pins"].items():
                require(span(lines, info[fmt]) == pin, info)
    expected = case.params["N"] if case.name.startswith("frame-generated") else 1
    require(len(names) == expected, (case.name, names))
    return names


def hardware(work, cmd, case):
    bits = ["".join(word(pins[n], width) for n, width in case.inputs.items()) for pins, _ in case.rows]
    (work / "rows.txt").write_text("\n".join(bits) + "\n")
    (work / "bench.v").write_text(bench(case.inputs, case.outputs, case.top, len(bits)))
    costs = {}
    for fmt, reader in FORMATS.items():
        dut = "dut." + fmt
        text = run_xdl(work, *cmd, "--emit", fmt, "--no-source-comments", notice=case.notice)
        (work / dut).write_text(text)
        call(work, "yosys", "-qp",
             f"{reader} {dut}; hierarchy -check -top {case.top}; proc; check -assert; "
             "write_verilog -noattr raw.v; synth -flatten -noabc; check -assert; scc -expect 0; "
             "write_json cells.json; write_verilog -noattr mapped.v")
        top = json.loads((work / "cells.json").read_bytes())["modules"][case.top]
        check_ports(top, case.inputs, case.outputs)
        costs[fmt] = logic(top)
        for source in (dut if fmt in ("sv", "v") else "raw.v", "mapped.v"):
            language = "-g2012" if source.endswith(".sv") else "-g2005"
            call(work, "iverilog", language, "-s", "bench", "-o", "sim", source, "bench.v")
            actual = call(work, "vvp", "sim").splitlines()
            for index, ((_, expected), observed) in enumerate(zip(case.rows, actual, strict=True), 1):
                require(observed.split() == list(expected.values()),
                        (case.name, fmt, source, index, observed, expected))
    return costs


def interpreted(work, cmd, case):
    text = "".join(json.dumps(dict(inputs=p)) + "\n" for p, _ in case.rows)
    (work / "events.jsonl").write_text(text)
    lines = run_xdl(work, *cmd, "--events", "events.jsonl", "--known-bits", "--batch-size", "128",
                    notice=case.notice).splitlines()
    require(json.loads(lines.pop()) == dict(events=len(case.rows), engine="interpreter",
                                            checked=0, status="ok"), case.name)
    observed = []
    for i, line in enumerate(lines, 1):
        event = json.loads(line)
        require(event["event"] == i and set(event["after"]) == set(case.outputs), (case.name, i))
        pins = {}
        for name, width in case.outputs.items():
            pin = event["after"][name]
            v, k = pin["value"], pin["known"]
            require(0 <= k < 1 << width and v >= 0 and v & ~k == 0, (i, name, pin))
            pins[name] = "".join(b if known == "1" else "x" for b, known in
                                 zip(word(v, width), word(k, width), strict=True))
        observed.append(pins)
    return observed


def samples_for(work, case):
    # Ignore artificial mid-cycle pulses in --sim. Compare each actual rising edge.
    samples, before = [], []
    clock = 0
    for index, (ins, expected) in enumerate(case.rows):
        if ins["clk"] and not clock:
            pins, prev = case.rows[index - 1]
            require(pins == dict(ins, clk=0), (case.name, index))
            before.append({k: int(v, 2) for k, v in prev.items()} if samples else None)
            samples.append(dict(inputs={k: v for k, v in ins.items() if k != "clk"},
                                expect={k: int(v, 2) for k, v in expected.items()}))
        clock = ins["clk"]
    (work / "samples.jsonl").write_text("".join(json.dumps(r) + "\n" for r in samples))
    return samples, before


def compiled(work, cmd, case, samples, before):
    args = [*cmd, "--sim", "samples.jsonl", "--engine", "orc"]
    if case.name == "probe-65-2":
        msg = call(work, *args, fails=True)
        require("E_TARGET: LLVM ORC supports values up to 128 bits, got 132 bits" in msg, msg)
        return "E_TARGET: 132 > 128"
    lines = run_xdl(work, *args, notice=case.notice).splitlines()
    size = len(samples)
    require(json.loads(lines.pop()) == dict(checked=size, engine="orc", samples=size, status="ok"), case.name)
    for i, (sample, prev, line) in enumerate(zip(samples, before, lines, strict=True), 1):
        row = json.loads(line)
        require(row == dict(sample=i, before=prev, after=sample["expect"]), (case.name, i, row))
    return size


def first_failure(work, cmd, case, fault):
    # An error can follow a successfully streamed prefix.
    job = subprocess.run([*cmd, "--sim", "samples.jsonl"], cwd=work, timeout=60,
                         text=True, capture_output=True)
    first = min(v["first"] for v in fault.values())
    msg = re.search(r"E_MISMATCH: sample (\d+) phase=after signal=(\w+) expected=(\d+) actual=(\d+)",
                    job.stderr)
    require(job.returncode == 1 and msg, (case.name, job.stderr))
    sample, pin, expected, actual = msg.groups()
    require((int(sample) - 1) * (4 if case.top == "FrameTags" else 2) + 2 == first
            and fault[pin]["first"] == first and int(fault[pin]["expected"], 2) == int(expected)
            and int(fault[pin]["observed"], 2) == int(actual), (case.name, fault, msg.group()))
    return msg.group()


def run_case(exe, orc, library, case):
    result = coverage(case)
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        path = work / (case.top + ".xdl")
        path.write_text(case.source)
        cmd = [exe, path.name]
        for p in case.deps:
            cmd.extend(["--lib", p])
        for key, value in case.params.items():
            cmd.extend(["-P", f"{key}={value}"])
        if "import std.queues" in case.source:
            cmd.extend(["--library-root", library])
            result["mapped"] = mappings(work, cmd, case, library)
        ir = json.loads(run_xdl(work, *cmd, "--emit", "ir", notice=case.notice))
        layout = inventory(ir)
        result.update(state_bits=layout["state_bits"], instances=len(layout["instances"]))
        diff = compare(case.rows, interpreted(work, cmd, case))
        require(not diff, (case.name, diff))
        samples, before = samples_for(work, case)
        result["orc"] = compiled(work, [orc, *cmd[1:]], case, samples, before)
        result["costs"] = hardware(work, cmd, case)
        changes = mutation(case)
        if changes:
            path.write_text(replace(case.source, *changes))
            actual = interpreted(work, cmd, case)
            diff = compare(case.rows, actual)
            require(diff, ("missed fault", case.name))
            message = first_failure(work, cmd, case, diff)
            # The faulty trajectory must also survive synthesis, bit for bit.
            bad = [(pins, obs) for (pins, _), obs in zip(case.rows, actual, strict=True)]
            hardware(work, cmd, edit_case(case, rows=bad))
            result["mutation"] = dict(message=message, pins=diff)
    return result


def run(exe, orc, library, jobs):
    compilers = [digest(exe), digest(orc)]
    errors = error_cases(exe, library)
    result = dict(compilers=compilers, library=digest(library / "std/XDelay.xdl"), errors=errors,
                  formats=list(FORMATS), cases={})
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        tasks = [(case.name, pool.submit(run_case, exe, orc, library, case)) for case in cases()]
        for name, task in tasks:
            result["cases"][name] = task.result()
    require(compilers == [digest(exe), digest(orc)], "compiler changed during replay")
    return result


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--compiler", type=Path, default=ROOT / "target/release/xdl")
    ap.add_argument("--orc", type=Path, help="ORC-enabled xdl if separate from --compiler")
    ap.add_argument("--library-root", type=Path, default=LIBRARY)
    ap.add_argument("--jobs", type=int, choices=range(1, 5), default=2)
    ap.add_argument("--write", action="store_true")
    args = ap.parse_args()
    data = run(args.compiler.resolve(strict=True), (args.orc or args.compiler).resolve(strict=True),
               args.library_root.resolve(strict=True), args.jobs)
    if args.write:
        REPORT.write_text(json.dumps(data, sort_keys=True, indent=2) + "\n")
    else:
        previous = json.loads(REPORT.read_bytes())
        previous["compilers"] = data["compilers"]
        require(previous == data, "archived results differ")
    records = data["cases"].values()
    passed = sum(type(v["orc"]) is int for v in records)
    print(len(records), "cases,", sum(v["events"] for v in records), "events, 9 paths,",
          passed, "ORC passes,", len(records) - passed, "wide ORC rejection,",
          sum("mutation" in v for v in records), "caught mutations,", len(data["errors"]), "expected diagnostics")


if __name__ == "__main__":
    main()
