"""Check accepted frames through stalls, bubbles, cancellation and a complete drain."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import shutil

from experiments.legacy_release import ROOT as V1
from ..stage52.fixtures import copy_fixture
from xumi_tools.coverage import require
from ..stage33b.__main__ import digest, run
from ..stage62mul.__main__ import inventory
from . import events

HERE = Path(__file__).resolve().parent
FLOW = V1 / "examples/stage62flow"
LIB = V1 / "stdlib/std/queues.xdl"
FORMS = ("explicit", "packed", "generated")
READ = {"v": "read_verilog", "sv": "read_verilog -sv", "rtlil": "read_rtlil", "gates": "read_rtlil"}


def bits(row):
    result = ""
    for name, w in (("ready_in", 1), ("valid_out", 1), ("tag", 5)):
        data = row["after"][name]
        result += "".join(str((data["value"] >> i) & 1) if data["known"] & (1 << i) else "x"
                          for i in reversed(range(w)))
    return result


def interpret(work, cmd):
    values = run(work, *cmd, "--events", "events.jsonl", "--known-bits", "--batch-size", "128").splitlines()
    require(json.loads(values.pop()) == dict(checked=0, status="ok", engine="interpreter", events=1600),
            "incomplete trace")
    return [bits(json.loads(row)) for row in values]


def compare(actual, expected):
    return [i for i, (a, b) in enumerate(zip(actual, expected, strict=True), 1) if a != b]


def hardware(work, cmd, fmt, expected):
    filename = f"dut.{fmt}"
    run(work, *cmd, "--emit", fmt, "--no-source-comments", "-o", filename)
    script = f"{READ[fmt]} {filename}; "
    rtl = filename
    if fmt in ("rtlil", "gates"):
        rtl = f"{fmt}.v"
        script += f"check -assert; write_verilog -noattr {rtl}; "
    mapped = fmt + "_mapped.v"
    run(work, "yosys", "-qp", script + "synth -flatten -noabc -top FrameTags; "
        f"check -assert; write_json {fmt}.json; write_verilog -noattr {mapped}")
    for file in (rtl, mapped):
        lang = "-g2012" if file.endswith(".sv") else "-g2005"
        run(work, "iverilog", lang, "-s", "bench", "-o", "dut.vvp", file, HERE / "bench.v")
        errors = compare(run(work, "vvp", "dut.vvp").splitlines(), expected)
        require(not errors, f"{work}/{file}: mismatches at {errors[:3]}")
    cells = json.loads((work / (fmt + ".json")).read_text())["modules"]["FrameTags"]["cells"]
    kinds = Counter(c["type"] for c in cells.values() if c["type"] != "$scopeinfo")
    require(not any("LATCH" in k for k in kinds), "unexpected latch")
    ff = sum(n for k, n in kinds.items() if "DFF" in k)
    return dict(ff=ff, logic=sum(kinds.values()) - ff, export=digest(work / filename),
                bytes=(work / filename).stat().st_size)


def last_mask_only(work, text, compiler, depth, expected):
    """A private one-stage variant. Only the external tag has an invalid-data contract."""
    src = LIB.with_name("XDelay.xdl").read_text()
    old = "valid ? slice(stages, TOTAL - 2, TOTAL - FRAME) : 0"
    require(src.count(old) == 1, "unknown masking logic")
    local = work / "internal"
    local.mkdir()
    for name in ("events.jsonl", "inputs.txt"):
        shutil.copyfile(work / name, local / name)
    (local / "XDelay.xum").write_text(src.replace(old, "slice(stages, TOTAL - 2, TOTAL - FRAME)"))
    (local / "library.xum").write_text('library Internal { export XDelay from "XDelay.xum" }\n')
    top = text.replace("std.queues", "local.taps").replace("drive tag = visible",
                                                         "drive tag = present ? visible : 0")
    (local / "FrameTags.xum").write_text(top)
    cmd = [compiler, "FrameTags.xum", "--library", "local.taps=library.xum", "-P", f"N={depth}"]
    require(not compare(interpret(local, cmd), expected), "moved mask changed frame tags")
    return {f: hardware(local, cmd, f, expected) for f in READ}


def check(root, compiler, form, depth):
    work = root / f"{form}-{depth}"
    work.mkdir()
    dut = FLOW / form / "FrameTags.xdl"
    text = dut.read_text()
    top = work / "FrameTags.xum"
    top.write_text(text)
    command = [compiler, top.name, "-P", f"N={depth}"]
    if form != "explicit":
        library = copy_fixture(LIB.parent, work / "std")
        command += ["--library", f"std.queues={library}/queues.xum"]
    ir = inventory(json.loads(run(work, *command, "--emit", "ir")))
    frames = 4 if form == "explicit" else depth
    require(ir["state_bits"] == 4 + 6 * frames, "wrong expanded bits")
    rows, counts = events(depth)
    expected = [value for _, value in rows]
    (work / "events.jsonl").write_text("".join(json.dumps(dict(inputs=p)) + "\n" for p, _ in rows))
    (work / "inputs.txt").write_text("".join("".join(map(str, p.values())) + "\n" for p, _ in rows))
    errors = compare(interpret(work, command), expected)
    require(not errors, f"{work}: mismatches at {errors[:3]}")
    exports = {fmt: hardware(work, command, fmt, expected) for fmt in READ}
    require(all(row["ff"] == 4 + 6 * depth for row in exports.values()), "unexpected register count")
    ablation = last_mask_only(work, text, compiler, depth, expected) if form == "generated" else None
    # Deliberately ignore backpressure when incrementing the sequence counter.
    token = "valid_in & advance & last"
    require(text.count(token) == 1, "missing sequence increment")
    top.write_text(text.replace(token, "valid_in & last"))
    fault = interpret(work, command)
    errors = compare(fault, expected)
    require(errors, "missed duplicate increment")
    hardware(work, command, "rtlil", fault)
    return dict(form=form, depth=depth, inputs=counts, source=digest(dut), inventory=ir, last_only=ablation,
                events=len(expected), trace=sha256("".join(expected).encode()).hexdigest(), exports=exports,
                fault=dict(first_event=errors[0], changes=len(errors)))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", required=True, type=Path)
    cli.add_argument("--compiler", type=Path, default="target/release/xumi")
    cli.add_argument("--compare", action="store_true")
    args = cli.parse_args()
    compiler = args.compiler.resolve(strict=True)
    root = args.out.resolve()
    root.mkdir(parents=True)
    tools = {k: digest(Path(shutil.which(k))) for k in ("iverilog", "vvp", "yosys")}
    tools.update(compiler=digest(compiler), bench=digest(HERE / "bench.v"), library=digest(LIB),
                 delay=digest(LIB.with_name("XDelay.xdl")))
    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs = [pool.submit(check, root, compiler, form, depth) for form in FORMS for depth in range(1, 5)]
        cases = [job.result() for job in jobs]
    result = dict(cases=cases, tools=tools)
    require(tools["compiler"] == digest(compiler), "compiler changed")
    (root / "results.json").write_text(json.dumps(result, sort_keys=True, indent=2) + "\n")
    if args.compare:
        prior = json.loads((HERE / "results.json").read_bytes())
        prior["tools"]["compiler"] = tools["compiler"]
        require(prior == result, "changed results")
    for row in cases:
        print(row["form"], row["depth"], row["inventory"]["state_bits"],
              [(s["ff"], s["logic"]) for s in row["exports"].values()], row["fault"])


if __name__ == "__main__":
    main()
