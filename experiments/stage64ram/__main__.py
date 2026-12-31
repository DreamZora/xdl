"""Rebuild the two physical mappings and challenge the SG13G2 timing boundary."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from xumi_tools.coverage import require
from xumi_tools.project.manifest import digest
from ..stage52mapping.__main__ import portable_digests
from ..stage60ram import MODEL
from . import DUT, HERE, INPUTS, OUTPUTS, SOURCES, WARMUP, encode, vectors


ROOT = HERE.parents[1]
BASE = HERE.relative_to(ROOT)
TOP = BASE / "BufferedMeter.xum"
TIMING = BASE / "budgets.xumt"
RELATED = BASE / "related.toml"
LIBS = [p.relative_to(ROOT) for p in SOURCES[1:]]
DESIGN = [TOP, "--lib", LIBS[0], "--lib", LIBS[1]]
TOOLS = [sys.executable, "-m", "xumi_tools"]
CELLS = {
    "rtlil": {"$scopeinfo": 2, "SB_CARRY": 8, "SB_DFF": 25, "SB_DFFE": 17, "SB_DFFESR": 11,
              "SB_DFFESS": 8, "SB_DFFSR": 4, "SB_LUT4": 52, "SB_RAM40_4K": 1},
    "gates": {"$scopeinfo": 2, "SB_DFFE": 4096, "SB_DFFESR": 26, "SB_DFFESS": 8,
              "SB_DFFSR": 4, "SB_LUT4": 3967},
}
LINKS = [["rx_clk", "history.0.0.RCLK"], ["rx_clk", "history.0.0.WCLK"], ["read_en", "history.0.0.RCLKE"]]
LINKS.extend([f"address[{i}]", f"history.0.0.RADDR[{i}]"] for i in range(8))


def run(*args, code=0):
    proc = subprocess.run(args, text=True, capture_output=True, timeout=240)
    require(proc.returncode == code, (args, proc.returncode, proc.stderr[-900:], proc.stdout[-480:]))
    if code and not proc.stdout:
        return proc.stderr.strip()
    return proc.stdout


def host(work, path, compiler):
    lock = work / (path.name + ".lock")
    run(compiler, "--extension", path, "--emit", "extension-lock", "-o", lock)
    return [*TOOLS, "extensions", "--extension", path, "--locked", lock, "--run"]


def check_timing(work, compiler):
    doc = json.loads(run(compiler, *DESIGN, "--timing", TIMING, "--emit", "timing"))
    require(doc["sta"] == "not_run" and not doc["unconstrained_clocks"] and not doc["unconstrained_io"],
            "incomplete timing intent or unexpected timing proof")
    resets = {}
    for item in doc["io_budgets"]:
        if item.get("reset"):
            require(item["active_high"] and item["edge"] == "rising" and item["direction"] == "input",
                    "incorrect synchronous reset")
            resets[item["port"]] = {k: item[k] for k in
                                    ("clock", "min_ns", "max_ns", "clocked_memories", "register_bits")}
    require(resets == dict(tx_rst=dict(clock="tx_clk", min_ns="1/10", max_ns="1/5",
                                       clocked_memories=0, register_bits=8),
                           rx_rst=dict(clock="rx_clk", min_ns="3/20", max_ns="9/20",
                                       clocked_memories=1, register_bits=14)), resets)
    wrong = work / "wrong.xumt"
    wrong.write_text(TIMING.read_text().replace("reset rx_rst relative rising(rx_clk)",
                                                "reset rx_rst relative rising(tx_clk)"))
    failure = run(compiler, *DESIGN, "--timing", wrong, "--emit", "timing", code=1)
    require("E_TIMING_TARGET: rx_rst: expected reset budget relative to rising(rx_clk)" in failure, failure)
    extension = host(work, Path("extensions/ihp/sg13g2"), compiler)
    blocked = json.loads(run(*extension, "ihp.sg13g2:dual", "--", *DESIGN, "--compiler", compiler,
                             "--liberty", os.environ["XUMI_LIBERTY"], "--timing", TIMING,
                             "--relation", RELATED, "--out", work / "sg", code=2))
    require(blocked == dict(status="error", code="E_UNMODELED",
                            error="E_UNMODELED: BufferedMeter: memory timing arcs")
            and not (work / "sg").exists(), blocked)
    return dict(resets=resets, sta=doc["sta"], wrong_clock="E_TIMING_TARGET", sg13g2=blocked)


def interpret(work, rows, compiler):
    text = run(compiler, *DESIGN, "--events", work / "logical.jsonl", "--batch-size", "47", "--known-bits")
    lines = text.splitlines()
    summary = json.loads(lines.pop())
    require(summary == dict(events=len(rows), checked=len(rows), status="ok", engine="interpreter"), summary)
    for i, (row, line) in enumerate(zip(rows, lines, strict=True), 1):
        state = {k: dict(value=v or 0, known=0 if v is None else (1 << OUTPUTS[k]) - 1)
                 for k, v in row["expect"].items()}
        require(json.loads(line) == dict(event=i, after=state), f"bit mismatch at event {i}")
    return summary


def contract(kind, count):
    return dict(format="xumi-replay-v1", top=DUT.top, inputs=INPUTS, outputs=OUTPUTS,
                cells=CELLS[kind], links=LINKS if kind == "rtlil" else [],
                clocks=dict(tx_clk="rising", rx_clk="rising"), events=count, warmup=WARMUP,
                model=dict(sources=["cells_sim.v"], defines=["NO_ICE40_DEFAULT_ASSIGNMENTS"],
                           files={"cells_sim.v": MODEL}))


def mapping(work, extension, kind, count, compiler):
    plan = work / (kind + ".json")
    plan.write_text(json.dumps(contract(kind, count), sort_keys=True) + "\n")
    stimulus = work / "vectors.jsonl"
    target = work / kind
    root = Path(os.environ["XUMI_ICE_ROOT"]) / "share/yosys/ice40"
    opts = ["--logic"] if kind == "gates" else []
    mapped = json.loads(run(*extension, "ice40.ram:map", "--", *DESIGN, "--compiler", compiler, *opts,
                            "--replay", plan, "--vectors", stimulus, "--model-root", root, "--out", target))
    require(mapped["backend"] == kind and mapped["cells"] == CELLS[kind]
            and mapped["functional_replay"] == "passed" and mapped["timing"] == "not_run", kind)
    trace = json.loads((target / "replay.json").read_bytes())
    net = target / "mapped.json"
    require(trace["inputs"] == dict(netlist=digest(net), vectors=digest(stimulus), contract=digest(plan))
            and trace["checked"] == count-WARMUP and trace["mismatches"] == 0, trace)
    hashes = portable_digests(target, mapped)
    # replay.json includes the digest of the literal Yosys installation path.
    del hashes["replay.json"]
    result = dict(artifacts=hashes, cells=trace["cells"], tools=trace["tools"], pins=trace["pins"],
                  clocks=trace["clocks"], status=trace["functional_replay"], checked=trace["checked"],
                  contract=digest(plan), timing=trace["timing"])
    if kind == "rtlil":
        require(mapped["matches"] == {"ram": {"history.0.0": dict(live_bits=16, pin="RDATA")}},
                "expected one live RAM")
        result["audit"] = json.loads(run(*extension, "ice40.ram:inspect", "--", net, "--top", DUT.top))
        require(result["audit"].pop("netlist") == digest(net), "incorrect audit input")
        data = json.loads(net.read_bytes())
        addr = data["modules"][DUT.top]["cells"]["history.0.0"]["connections"]["RADDR"]
        addr[0], addr[1] = addr[1], addr[0]
        bad = work / "swap.json"
        bad.write_text(json.dumps(data))
        fault = json.loads(run(*TOOLS, "replay", plan, "--netlist", bad, "--vectors", stimulus,
                               "--model-root", root, code=1))
        require(fault["pins"]["mismatches"] == LINKS[3:5] and fault["first"]["port"] == "observed"
                and fault["functional_replay"] == "failed", fault)
        result["fault"] = {k: fault[k] for k in ("pins", "first", "mismatches")}
    return result


def rebuild(work, compiler):
    rows, counts = vectors()
    (work / "logical.jsonl").write_text(encode(rows))
    (work / "vectors.jsonl").write_text(encode(rows, warmup=WARMUP))
    timing = check_timing(work, compiler)
    interpreter = interpret(work, rows, compiler)
    extension = host(work, Path("extensions/ice40/ram"), compiler)
    maps = {kind: mapping(work, extension, kind, len(rows), compiler) for kind in CELLS}
    require(maps["rtlil"]["artifacts"]["ir.json"] == maps["gates"]["artifacts"]["ir.json"],
            "the two targets must have identical elaborated inputs")
    return dict(inputs={str(f): digest(f) for f in (TOP, *LIBS, TIMING, RELATED)},
                compiler_sha256=digest(compiler),
                vectors=digest(work / "vectors.jsonl"), logical=digest(work / "logical.jsonl"),
                packages={p.stem: digest(p) for p in sorted(work.glob("*.lock"))}, model=MODEL,
                counts=counts, interpreter=interpreter, timing=timing, maps=maps)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="xumi-64ram-") as tmp:
        result = rebuild(Path(tmp), args.compiler)
    if args.compare:
        old = json.loads((HERE / "results.json").read_bytes())
        if old["compiler_sha256"] != result["compiler_sha256"]:
            print("compiler sha256 changed", old["compiler_sha256"], "->", result["compiler_sha256"],
                  file=sys.stderr)
        require(result == dict(old, compiler_sha256=result["compiler_sha256"]), "archive differs")
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
