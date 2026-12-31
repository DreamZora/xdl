"""Route Xumi's direct word netlist, or replay each archived configuration and its bit fault."""
import argparse
from collections import Counter
import gzip
import json
from pathlib import Path
import re
import shutil

from ..stage11.flow import MANIFEST, resolve, tools
from ..stage33b.__main__ import digest, run
from ..stage36a import audit, oracle
from ..stage36a.oracle import require
from ..stage36c import SOCKET, variant
from . import CASES, HERE, compare, pinout, placement, prepare


SYNTH = ("read_rtlil ram.il; synth_ice40 -device hx -top Ram -json mapped.json; "
         "check -assert; write_verilog -noattr mapped.v")
RAM = "SB_RAM40_4K"


def simulate(work, model, case, label, counts, flip=False):
    flags = ["-DSOCKET"] if label == "chip" else []
    libs = [model] if label != "raw" else []
    run(work, "iverilog", "-g2012", "-DNO_ICE40_DEFAULT_ASSIGNMENTS", *flags,
        "-s", "tb", "-o", label+".vvp", label+".v", *libs, "bench.sv", log=label+".warnings")
    warnings = (work/(label+".warnings")).read_text()
    if label == "routed":
        require(re.fullmatch(r"bench.sv:\d+: warning: output port q is coerced to inout.\n", warnings),
                f"unexpected routed IO diagnostics {warnings[:500]}")
    else:
        require(not warnings, warnings[:500])
    require(audit.elaborated(work/(label+".vvp")) == counts, "missing elaborated primitives")
    trace = run(work, "vvp", label+".vvp")
    (work/(label+".log")).write_text(trace)
    return compare(trace, case, flip)


def decode(work, case, model, flip=False):
    run(work, "iceunpack", "ram.bin", "decoded.asc")
    run(work, "icepack", "decoded.asc", "again.bin")
    require((work/"ram.bin").stat().st_size == 32220 and
            (work/"ram.bin").read_bytes() == (work/"again.bin").read_bytes(), "configuration round trip")
    source = run(work, "icebox_vlog", "-D", "-d", "tq144", "-l", "-n", "Chip", "decoded.asc")
    (work/"chip.v").write_text(source)
    site = audit.decoded(source, (work/"decoded.asc").read_text(), flip)
    ports = pinout(work, source, case)
    trace = simulate(work, model, case, "chip", {RAM: 1}, flip)
    files = ("bench.sv", "stimulus.txt", "ram.bin", "decoded.asc", "chip.v")
    return dict(site=site, pins=ports, trace=trace, sha256={f: digest(work/f) for f in files})


def flip_init(work, case, model):
    # Change just the RAM bit in the decoded configuration, repack and
    # decode the new binary. Check that the decoded design changed nowhere else.
    bad = work/"flip"
    prepare(bad, case)
    original = (work/"decoded.asc").read_text()
    a, b = (f"{audit.expected_init(f)['INIT_A']:064x}" for f in (False, True))
    require(original.count(a) == 1 and int(a, 16)^int(b, 16) == 1 << 221, "wrong fault location")
    (bad/"fault.asc").write_text(original.replace(a, b))
    run(bad, "icepack", "fault.asc", "ram.bin")
    result = decode(bad, case, model, True)
    for name in ("decoded.asc", "chip.v"):
        require((work/name).read_text().replace(a, b) == (bad/name).read_text(),
                f"unexpected additional edits in {name}")
    return result


def interpreter(work, case, args):
    with (work/"inputs.jsonl").open("w") as stream:
        for _, pins in oracle.transactions():
            print(json.dumps(dict(inputs=pins)), file=stream)
    records = run(work, *args, "--sim", "inputs.jsonl", "--batch-size", "67").splitlines()
    summary = json.loads(records.pop())
    require(summary == dict(engine="interpreter", status="ok", samples=len(records), checked=0),
            "wrong interpreter summary")
    lines = []
    for step, record in enumerate(records, 1):
        row = json.loads(record)
        require(row["sample"] == step and (row["before"] is None) == (step == 1), "wrong sample order")
        if step > 1:
            lines.append(f"{step} P {row['before']['q']:016b}")
        lines.append(f"{step} S {row['after']['q']:016b}")
    lines.append(f"END {len(records)}")
    return compare("\n".join(lines)+"\n", case)


def rebuild(work, case, compiler, base, model):
    (work/"Ram.xum").write_text(variant("new", case))
    shutil.copyfile(SOCKET/"data.hex", work/"data.hex")
    args = (compiler, "Ram.xum", "--image", "DATA=data.hex")
    run(work, *args, "--emit", "rtlil", "-o", "ram.il")
    run(work, *args, "--emit", "netmap", "-o", "map.json")
    check = json.loads(run(work, *args, "--verify-map", "map.json", "--verify-rtlil", "ram.il"))
    meta = json.loads((work/"map.json").read_bytes())
    require(check["ok"] and set(check["verified"]) == {"map", "rtlil"}
            and meta["images"] == {"DATA": digest(work/"data.hex")}
            and meta["outputs"]["rtlil"]["sha256"] == digest(work/"ram.il"), "wrong snapshot")
    require("xumi$cells$ram$previous_q" in (work/"ram.il").read_text(), "enable RTLIL forwarding")
    source = interpreter(work, case, args)
    # The raw simulation is the only use of this separate Verilog export.
    run(work, "yosys", "-qp", "read_rtlil ram.il; check -assert; write_verilog -noattr raw.v")
    run(work, "iverilog", "-g2001", "-tnull", "raw.v")
    reference = simulate(work, model, case, "raw", {})
    (work/"synth.log").write_text(run(work, "yosys", "-p", SYNTH, log="synth.err"))
    mapped = json.loads((work/"mapped.json").read_bytes())["modules"]["Ram"]
    counts = dict(Counter(c["type"] for c in mapped["cells"].values()))
    require(counts.get(RAM) == 1, "missing inferred block")
    mapped_trace = simulate(work, model, case, "mapped", counts)
    run(work, *base, "--pcf", "pins.pcf", "--json", "mapped.json", "--seed", "41", "--placer", "heap",
        "--router", "router1", "--freq", "25", "--report", "timing.json", "--write", "routed.json",
        "--asc", "pins.asc", log="route.log")
    run(work, "icepack", "pins.asc", "ram.bin")
    decoded = decode(work, case, model)
    layout = json.loads((work/"routed.json").read_bytes())["modules"]["top"]
    fmax = json.loads((work/"timing.json").read_bytes())["fmax"]
    physical = placement(work, mapped, layout, decoded["site"], fmax, case)
    run(work, "yosys", "-qp", "read_json routed.json; rename top Ram; write_verilog -noattr routed.v")
    routed_trace = simulate(work, model, case, "routed", physical["routed"] | {RAM: 1})
    require(source == reference == mapped_trace == routed_trace == decoded["trace"], "inconsistent traces")
    (work.parent/f"{case}.bin.gz").write_bytes(gzip.compress((work/"ram.bin").read_bytes(), mtime=0))
    files = ("Ram.xum", "data.hex", "pins.pcf", "ram.il", "map.json", "mapped.v", "raw.v", "routed.v")
    return dict(**physical, mapped=counts, interpreter=source, raw=reference,
                mapped_sim=mapped_trace, routed_sim=routed_trace,
                decoded=decoded, flip=flip_init(work, case, model), sha256={f: digest(work/f) for f in files})


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    mode = cli.add_mutually_exclusive_group(required=True)
    mode.add_argument("--compiler", type=Path)
    mode.add_argument("--replay", type=Path, metavar="CELLS_SIM")
    cli.add_argument("--out", required=True, type=Path)
    cli.add_argument("--compare", action="store_true")
    args = cli.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    if args.replay or args.compare:
        prior = json.loads((HERE/"results.json").read_bytes())
    if args.replay:
        model = args.replay.resolve(strict=True)
        require(digest(model) == prior["tools"]["sha256"]["cells_sim"], "different simulation models")
        for case in CASES:
            work, old = out/case, prior["cases"][case]
            prepare(work, case)
            (work/"ram.bin").write_bytes(gzip.decompress((HERE/f"{case}.bin.gz").read_bytes()))
            require(digest(work/"ram.bin") == old["decoded"]["sha256"]["ram.bin"], "stale archive")
            require(decode(work, case, model) == old["decoded"], "configuration trace changed")
            require(flip_init(work, case, model) == old["flip"], "fault trace changed")
            print(case, "replayed", old["decoded"]["pins"], "pins and INIT_A fault")
        return
    compiler = args.compiler.resolve(strict=True)
    base, model, versions = tools(out, resolve(MANIFEST))
    versions["sha256"]["cells_sim"] = digest(model)
    result = dict(tools=versions, seed=41, synth=SYNTH, compiler=digest(compiler), cases={})
    for case in CASES:
        prepare(out/case, case)
        row = rebuild(out/case, case, compiler, base, model)
        result["cases"][case] = row
        print(case, row["mapped"], row["routed"], row["fmax_MHz"], flush=True)
    require(digest(compiler) == result["compiler"] and digest(model) == versions["sha256"]["cells_sim"],
            "compiler or model changed")
    (out/"results.json").write_text(json.dumps(result, indent=2, sort_keys=True)+"\n")
    if args.compare:
        print("compiler changed", prior["compiler"] != result["compiler"])
        require(dict(prior, compiler=result["compiler"]) == result, "different hardware report")


if __name__ == "__main__":
    main()
