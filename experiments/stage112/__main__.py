"""Resolve physical paths across the logger register and replay the HX1K bitstream."""
import argparse
from collections import Counter
from decimal import Decimal
import json
import os
from pathlib import Path
import re

from ..stage11.flow import MANIFEST, resolve, tools
from ..stage33b.__main__ import run
from ..stage36a import audit
from ..stage36a.oracle import image, require
from ..stage64ram.__main__ import host
from ..stage66route import PACKAGE
from ..stage101.devices import lineage
from ..stage101.devices.memory import FORMATS, load
from . import oracle, replay

ROOT = Path.cwd()
HERE = replay.HERE.relative_to(ROOT)
IMAGE = "DATA=experiments/stage36a/data.hex"
TIMING = HERE/"ports.xumt"
TOP = "event_log"
SEED = 41


def deliver(work, binary, source, reference, vectors):
    """Compare both binaries before relying on a single physical implementation."""
    work.mkdir()
    replay.prepare(work, vectors)
    rows = work/"rows.jsonl"
    rows.write_text("".join(json.dumps(v) + "\n" for v in vectors))
    for folder, exe in (("baseline", reference), ("candidate", binary)):
        out = work/folder
        out.mkdir()
        cmd = [exe, source, "--image", IMAGE, "--timing", TIMING]
        summary = json.loads(run(ROOT, *cmd, "--sim", rows).splitlines()[-1])
        require(summary == dict(status="ok", checked=len(vectors), samples=len(vectors),
                                engine="interpreter"), summary)
        check = ["--verify-map", out/"netmap"]
        for fmt in (*FORMATS, "netmap", "timing"):
            run(ROOT, *cmd, "--emit", fmt, "-o", out/fmt)
            if folder == "candidate":
                require((work/"baseline"/fmt).read_bytes() == (out/fmt).read_bytes(),
                        f"changed {fmt}; rerun both designs")
            if fmt in FORMATS:
                check.extend(["--verify-"+fmt, out/fmt])
        verified = json.loads(run(ROOT, *cmd, *check))
        require(verified == dict(ok=True, top=TOP, verified=["map", *sorted(FORMATS)]), verified)

    results = {}
    for fmt, reader in FORMATS.items():
        design = "candidate/"+fmt
        if fmt in ("v", "sv"):
            design = f"raw.{fmt}"
            (work/design).write_bytes((work/"candidate"/fmt).read_bytes())
        else:
            run(work, "yosys", "-qp", f"{reader} {design}; hierarchy -top {TOP}; "
                f"check -assert; write_verilog -noattr {fmt}.v")
            design = fmt+".v"
        results[fmt] = replay.simulate(work, design, vectors)
    return results


def capacity(work, base, model, vectors):
    """Count gates and show the actual placement refusal, not just an estimate."""
    run(work, "yosys", "-qp", "read_rtlil candidate/gates; synth_ice40 -device hx "
        "-top event_log -json gates.json; check -assert; write_verilog -noattr logic.v")
    cells = Counter(c["type"] for c in load(work/"gates.json")["modules"][TOP]["cells"].values())
    require(not cells["SB_RAM40_4K"], "review RAM inference in generic gate graph")
    observed = replay.simulate(work, "logic.v", vectors, model, cells)
    run(work, *base, "--json", "gates.json", "--pcf", replay.PCF, "--freq", "25",
        "--seed", str(SEED), "--placer", "heap", "--router", "router1", "--asc", "logic.asc",
        log="capacity.log", status=255)
    text = (work/"capacity.log").read_text()
    needed = int(re.search(r"ICESTORM_LC:\s+(\d+)/\s+1280", text)[1])
    require(needed > 1280 and "no BELs remaining to implement cell type 'ICESTORM_LC'" in text
            and not (work/"logic.asc").exists(), "unexplained placement failure")
    return dict(cells=cells, observations=observed, needed=needed, available=1280)


def route(extension, compiler, sources, out, timing=TIMING, code=3):
    result = run(ROOT, *extension, "ice40.ram:timing", "--", *sources, "--image", IMAGE,
                 "--timing", timing, "--compiler", compiler, "--pcf", replay.PCF,
                 "--share", Path(os.environ["XUMI_ICE_ROOT"])/"share", "--seed", str(SEED),
                 "--out", out, status=code, log=out.with_suffix(".log"))
    if code == 2:
        require("incomplete or unsupported timing constraints" in out.with_suffix(".log").read_text()
                and not out.exists(), "unexpected missing timing result")
        return
    result = json.loads(result)
    require(result["status"] == ("incomplete" if code == 3 else "violated")
            and bool(result["negative_estimates"]) == (code == 1), result)
    return result


def path_summary(work, route_dir, label):
    """Join actual RAM starts to external outputs at the same register clock pin."""
    mapped = load(route_dir/"mapped.json")["modules"][TOP]
    routed = load(route_dir/"routed.json")["modules"]["top"]
    netmap = load(work/"candidate/netmap")
    coverage = load(route_dir/"coverage.json")
    mapping = load(route_dir/"mapping.json")
    unit = netmap["definitions"][TOP]
    operation, = mapping["operations"]["ram"]
    name, = mapping["matches"]["ram"]
    require(mapping["matches"]["ram"][name] == dict(live_bits=16, pin="RDATA")
            and operation["instance"] == TOP and operation["source"] == unit["source"]
            and operation["at"] == unit["memories"]["entries"]["source"], operation)
    ram = audit.memory(routed["cells"], "ICESTORM_RAM", False)
    physical_name, = [k for k, cell in routed["cells"].items() if cell is ram]
    rows = load(route_dir/"paths.json")["paths"]
    reads = [r for r in rows if r["kind"] == "internal"
             and r["start"].startswith(physical_name+"/RDATA_")]
    outputs = [r for r in rows if (r["output_port"] or "").startswith("published[")]
    registers = {r["capture_pin"] for r in reads}
    require(len(registers) == 16 and registers == {r["launch_pin"] for r in outputs},
            "unmatched capture and launch points")
    sinks = [routed["cells"][r.rsplit("/", 1)[0]] for r in registers]
    require(all(cell["parameters"]["DFF_ENABLE"] == "1" for cell in sinks),
            "expected physical register boundary")
    combined = sum(sum(bool(cell["connections"][f"I{i}"]) for i in range(4)) > 1
                   for cell in sinks)
    pairs = set()
    for a in reads:
        lane = int(a["start"].rsplit("_", 1)[1])
        bit = int(f"{lane:04b}"[::-1], 2)
        for b in outputs:
            if b["launch_pin"] == a["capture_pin"]:
                pairs.add((bit, b["output_port"]))
    require(pairs == {(b, f"published[{i}]") for b in range(16) for i in (b, b-1) if i >= 0},
            "unexpected data support through register")
    require((len(reads), len(outputs)) == ((31, 16) if label == "before" else (16, 31)),
            "logic moved across register")
    source = Path(unit["source"]).read_text().splitlines()
    report = unit["signals"]["report"]
    next_at = report["drivers"]["next"]["source"]
    drive_at = unit["signals"]["published"]["drivers"]["drive"]["source"]
    site = next_at if label == "before" else drive_at
    require(source[site["line"]-1][site["column"]-1:site["end_column"]-1] == "^", "lost xor")
    signals = list(lineage.signals(netmap, "rtlil", "design.il"))
    require(lineage.trace(mapped, [s for s in signals if s[0] == "report"], False)
            == {"exact": 1}, "report not attributable to source register")
    require(coverage["sta"] == "not_signed_off" and coverage["spec"]["periods"] == {"clk": 40000}
            and len(coverage["spec"]["budgets"]) == 68, "missing I/O or clock")
    require(all(r["slack_ps"] is None for r in rows if r["kind"] != "internal"),
            "I/O slack attributed to incomplete model")

    def longest(paths):
        row = max(paths, key=lambda r: Decimal(r["model_ps"]))
        return {k: row[k] for k in ("start", "end", "setup_ps", "model_ps", "slack_ps")}

    return dict(file=unit["source"], ram=operation["at"], register=report["source"],
                xor=site, name_coverage=lineage.trace(routed, signals, True),
                ram_to_register=len(reads), register_to_pad=len(outputs), support=len(pairs),
                registers_with_multiple_data_inputs=combined,
                read=longest(reads), published=longest(outputs),
                same_domain=longest(r for r in rows if r["kind"] == "internal"),
                clocks=coverage["fmax"], checked=coverage["checked"], gaps=coverage["gaps"],
                io_bits=len(coverage["spec"]["budgets"]), status=coverage["status"],
                summary=coverage["summary"], ram_arcs=coverage["ram"])


def exercise(work, label, compiler, reference, extension, base, model, vectors):
    src = HERE/label/"try1.xum"
    samples = deliver(work, compiler, src, reference, vectors)
    folder = work/"route"
    route(extension, compiler, [src], folder)
    mapped = load(folder/"mapped.json")["modules"][TOP]
    report = load(folder/"mapping.json")
    require(report["cells"] == Counter(c["type"] for c in mapped["cells"].values()),
            "different mapped resources")
    audit.memory(mapped["cells"], "SB_RAM40_4K", False)
    run(folder, "yosys", "-qp", "read_json mapped.json; write_verilog -noattr mapped.v")
    replay.prepare(folder, vectors)
    samples["mapped"] = replay.simulate(folder, "mapped.v", vectors, model, report["cells"])
    placed = load(folder/"routed.json")["modules"]["top"]
    counts = Counter(c["type"] for c in placed["cells"].values())
    require(counts == {k: n["used"] for k, n in load(folder/"report.json")["utilization"].items()
                       if n["used"]}, "placement inventory")
    site = audit.memory(placed["cells"], "ICESTORM_RAM", False)["attributes"]["NEXTPNR_BEL"]
    result = replay.physical(folder, model, counts, site, vectors)
    require(result["chip"]["writes"] == oracle.counts(vectors)["writes"], "different write count")
    return dict(samples=samples, mapped=report["cells"], physical=counts, site=site,
                replay=result, feedback=path_summary(work, folder, label),
                direct_gates=capacity(work, base, model, vectors))


def challenge(out, compiler, extension):
    source = HERE/"after/try1.xum"
    short = out/"fast.xumt"
    short.write_text(TIMING.read_text().replace("40ns", "1ns"))
    violated = route(extension, compiler, [source], out/"tight", short, 1)
    partial = out/"partial.xumt"
    partial.write_text("\n".join(line for line in TIMING.read_text().splitlines()
                                 if "input freeze" not in line) + "\n")
    route(extension, compiler, [source], out/"missing", partial, 2)
    unsupported = out/"forward.xum"
    unsupported.write_text(source.read_text().replace("read_old", "read_new"))
    run(ROOT, *extension, "ice40.ram:map", "--", unsupported, "--image", IMAGE,
        "--compiler", compiler, "--out", out/"unsupported", status=1, log=out/"unsupported.log")
    require("unsupported ram read_new" in (out/"unsupported.log").read_text()
            and not (out/"unsupported").exists(), "unsupported mapping not rejected")
    return dict(tight=violated, missing_budget="rejected", read_new="rejected")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, required=True)
    cli.add_argument("--baseline", type=Path, required=True)
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    root = args.out.resolve()
    root.mkdir(parents=True)
    require([int(line, 16) for line in Path(IMAGE.split("=")[1]).read_text().splitlines()] == image(),
            "initial image mismatch")
    engine, old = args.compiler.resolve(strict=True), args.baseline.resolve(strict=True)
    extension = host(root, PACKAGE, engine)
    base, model, versions = tools(root, resolve(MANIFEST))
    rows = oracle.rows()
    data = dict(tools=versions["versions"], counts=oracle.counts(rows), faults=oracle.selfcheck(),
                controls=challenge(root, engine, extension))
    for label in ("before", "after"):
        data[label] = exercise(root/label, label, engine, old, extension, base, model, rows)
        print(label, data[label]["physical"], data[label]["feedback"]["same_domain"])
    (root/"results.json").write_text(json.dumps(data, indent=2, sort_keys=True)+"\n")
