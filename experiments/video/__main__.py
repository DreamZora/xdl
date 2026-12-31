"""Replay a complete frame corpus and six independently predicted source mutations."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from ..stage5.runner import edit
from ..stage7a.runner import check_hierarchy, check_ports, invoke, success
from ..stage7d.measure import digest, version
from ..stage8a.small import ALLOWED
from ..stage8b.hardware.audit import mapped, module_for
from ..stage8b.hardware.runner import TARGETS, replay
from ..stage8b.simulation.runner import events
from ..stage8b.simulation.trace import implicit, samples
from ..syntax.verify_rtl import ROOT, check_language, run, write_dut, yosys_read
from ..window.hardware import audit_banks, audit_gates, placement
from . import CASE, PORTS, SOURCES, W
from .oracle import coverage, suite

WINDOW = SimpleNamespace(top="Window$W$7$H$5$P$8", width=W, bits=8)
GRAPH = {CASE.top: dict(window=WINDOW.top, stage="Elastic$W$15"), WINDOW.top: {}, "Elastic$W$15": {}}
FAULTS = {
    "bleed": ("Window.xdl", "(x >= 2)", "(x >= 1)", (18, "after", "valid_out", "0", "1")),
    "gradient": ("VideoEdge.xdl", "dx +% dy", "dx +% dx", (19, "after", "strength", "00010000", "00000100")),
    "lost_tail": ("VideoEdge.xdl", "cat(window.last_out,", "cat(window.last_out & 0,",
                  (37, "after", "last_out", "1", "0")),
    "lost_pixel": ("Window.xdl", "take & complete", "take & complete & !end_frame",
                   (37, "after", "valid_out", "1", "0")),
    "drift": ("Window.xdl", "let take = space & valid_in", "let take = valid_in",
              (94, "after", "strength", "11111111", "00000000")),
    "stall": ("next.xdl", "!full | ready_out", "!full | ready_out | valid_in",
              (90, "before", "ready_in", "0", "1")),
}


def hardware(work, command, target, mapping, rows, fault):
    text = success(invoke(work, command, "--emit", target))
    placement((work/"Window.xdl").read_text(), text, WINDOW, target, mapping)
    if target in ALLOWED:
        (work/"dut.il").write_text(text)
        read, inspect, artifact = "read_rtlil dut.il", "write_verilog -noattr raw.v", "raw.v"
    else:
        write_dut(work, text, target)
        read, inspect = yosys_read(target), "proc; opt; memory_share; memory_collect; opt_clean"
        artifact = f"dut.{target}"
    run(work, "yosys", "-q", "-p",
        f"{read}; hierarchy -check -top {CASE.top}; design -save original; "
        f"{inspect}; check -assert; write_json raw.json; design -load original; "
        f"synth -top {CASE.top} -flatten -noabc; check -assert; scc -expect 0; "
        "select -assert-none t:$mem*; write_json mapped.json; write_verilog -noattr mapped.v")
    raw = json.loads((work/"raw.json").read_bytes())["modules"]
    check_hierarchy(raw, GRAPH, netlist=True)
    check_ports(raw[CASE.top], dict(clk=1, **PORTS[0]), PORTS[1])
    (audit_gates if target == "gates" else audit_banks)(WINDOW, raw[WINDOW.top])
    if target in ALLOWED:
        check_language(work, "v", "raw")
        extra = {"$_DFFE_PP_"} if target == "gates" else {"$mem_v2"}
        kinds = {cell["type"] for m in raw.values() for cell in m["cells"].values()}
        if kinds - raw.keys() - ALLOWED[target] - extra:
            raise ValueError(f"unexpected {target} cells {kinds}")
    check_language(work, "v", "mapped")
    flat = module_for(CASE, json.loads((work/"mapped.json").read_bytes())["modules"])
    # Flattening a hierarchy preserves $scopeinfo records for the two children.
    cells = {k: c for k, c in flat["cells"].items() if c["type"] != "$scopeinfo"}
    circuit = mapped(flat | dict(cells=cells))
    circuit["metadata"] = len(flat["cells"]) - len(cells)
    replay(work, CASE, rows, artifact, fault)
    return dict(sha256=sha256(text.encode()).hexdigest(), bytes=len(text.encode()), **circuit)


def verify(compiler, rows, mutation=None, *, quick=False):
    with TemporaryDirectory(prefix="xumi-video-") as tmp:
        work = Path(tmp)
        command = [compiler]
        for file in SOURCES:
            path = ROOT/file
            (work/path.name).write_bytes(path.read_bytes())
            if len(command) > 1:
                command.append("--lib")
            command.append(path.name)
        record, fault = {}, None
        if mutation:
            name, old, new, fault = FAULTS[mutation]
            path = work/name
            source = path.read_text()
            path.write_text(edit(source, old, new))
            record.update(file=name, line=source[:source.index(old)].count("\n")+1, first_difference=fault)
        output = events(work, command, rows, PORTS[1], expected=fault)
        record["events_sha256"] = sha256(output.encode()).hexdigest()
        if not fault:
            (work/"input.jsonl").write_text(samples(rows))
            result = success(invoke(work, command, "--sim", "input.jsonl"))
            implicit(rows, PORTS[1], result)
            record["sim_sha256"] = sha256(result.encode()).hexdigest()
        meta = json.loads(success(invoke(work, command, "--emit", "netmap")))
        check_hierarchy(meta["definitions"], GRAPH)
        if meta["sources"] != {p.name: digest(p) for p in work.glob("*.xdl")}:
            raise ValueError("source inventory mismatch")
        record["sources"] = meta["sources"]
        if not quick:
            record["hardware"] = {t: hardware(work, command, t, meta, rows, fault) for t in TARGETS}
        return record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--quick", action="store_true", help="only replay the interpreter paths")
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    compiler = args.compiler.resolve(strict=True)
    rows, frames = suite()
    report = dict(compiler=digest(compiler), samples=len(rows), coverage=coverage(rows, frames),
                  corpus_sha256=sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest())
    if not args.quick:
        report.update(yosys=version("yosys", "-V"), iverilog=version("iverilog", "-V"))
    for key in ("baseline", *FAULTS):
        report[key] = verify(compiler, rows, None if key == "baseline" else key, quick=args.quick)
        print(key, report[key].get("first_difference", report["coverage"]), flush=True)
    if digest(compiler) != report["compiler"]:
        raise ValueError("compiler changed during replay")
    if args.json:
        if args.json.resolve() == compiler:
            parser.error("cannot overwrite the compiler")
        args.json.write_text(json.dumps(report, indent=2, sort_keys=True)+"\n")


if __name__ == "__main__":
    main()
