"""Rebuild and simulate the dual-clock R8 peripheral subsystem on HX1K."""

import argparse
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

from ..example_history import ROOT as HISTORY
from ..r8.generate import named_domain
from ..stage11.flow import MANIFEST, resolve, tools
from . import audit, oracle
from .audit import require

HERE = Path(__file__).resolve().parent
# Archive verification is tied to the exact three inputs used for the bitstreams.
EXAMPLES = HISTORY / "examples"


CASES = [
    ("nominal", 25, False, None),
    ("swap", 25, True, dict(step=17, phase="S", pin=94, signal="done", expected="1", actual="0")),
    ("fast", 24, False, dict(step=252, phase="I", pin=91, signal="uart_tx", expected="0", actual="1"))]


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run(work, *args, log=None, status=0):
    result = subprocess.run(args, cwd=work, env=dict(os.environ, PYTHONHASHSEED="0"),
                            capture_output=True, text=True, timeout=120)
    if log:
        (work/log).write_text(result.stderr)
    if result.returncode != status:
        raise RuntimeError(f"{args}: {result.returncode}\n{result.stderr[-1800:]}\n{result.stdout[-700:]}")
    return result.stdout


def prepare(work, compiler, div, swap):
    for file in ("Peripheral.xdl", "bench.sv", "pins.sv", "board.pcf"):
        shutil.copyfile(HERE/file, work/file)
    shutil.copyfile(EXAMPLES/"r8/BoardIo.xdl", work/"BoardIo.xdl")
    for source, dest in (("uart/UartTx.xdl", "UartTx.xdl"), ("fifo2/next.xdl", "Fifo2.xdl")):
        (work/dest).write_text(named_domain((EXAMPLES/source).read_text()))
    if swap:
        pcf = work/"board.pcf"
        pcf.write_text(pcf.read_text().replace("done 94", "done 95").replace("fault 95", "fault 94"))
    oracle.prepare(work)
    cmd = (compiler, "Peripheral.xdl", "--lib", "BoardIo.xdl", "--lib", "UartTx.xdl",
           "--lib", "Fifo2.xdl", "-P", f"DIV={div}")
    run(work, *cmd, "--emit", "map", "-o", "map.json")
    run(work, *cmd, "--emit", "sv", "-o", "dut.sv")
    verified = json.loads(run(work, *cmd, "--verify-map", "map.json", "--verify-sv", "dut.sv"))
    require(verified["ok"] and verified["verified"] == ["map", "sv"], "verification failed")
    paths = json.loads((work/"map.json").read_text())["paths"]
    require(paths == {"Peripheral": "Peripheral", "Peripheral.io": "BoardIo",
                      "Peripheral.transmitter": f"UartTx$DIV${div}",
                      "Peripheral.transmitter.queue": "Fifo2$W$8"}, "wrong elaboration")
    if div == 25 and not swap:
        events = run(work, *cmd, "--events", "events.jsonl")
        (work/"events.log").write_text(events)
        lines = events.splitlines()
        require(len(lines) == 3*oracle.STEPS + 1 and json.loads(lines[-1]) ==
                dict(checked=3*oracle.STEPS, engine="interpreter", events=3*oracle.STEPS, status="ok"),
                "incomplete event checks")


def unpack(work):
    run(work, "iceunpack", "pins.bin", "unpack.asc")
    run(work, "icepack", "unpack.asc", "copy.bin")
    require((work/"pins.bin").stat().st_size == 32220 and
            (work/"pins.bin").read_bytes() == (work/"copy.bin").read_bytes(), "bitstream round trip")
    decoder = ("icebox_vlog", "-d", "tq144", "-l", "-n", "Chip", "unpack.asc")
    text = run(work, *decoder)
    (work/"unpacked.v").write_text(text)
    (work/"socket.v").write_text(audit.declarations(text))
    run(work, decoder[0], "-D", *decoder[1:], log="strict.log", status=1)
    return text


def build(work, base, model):
    run(work, "yosys", "-qp", "read_verilog -sv dut.sv pins.sv; "
        "synth_ice40 -top Pins -device hx -json mapped.json; check -assert; write_verilog -noattr mapped.v")
    run(work, *base, "--pcf", "board.pcf", "--json", "mapped.json", "--seed", "41",
        "--placer", "heap", "--router", "router1", "--freq", "25", "--report", "timing.json",
        "--write", "routed.json", "--asc", "pins.asc", log="route.log")
    run(work, "icepack", "pins.asc", "pins.bin")
    text = unpack(work)
    result = audit.review(work, model.read_text(), text, (work/"route.log").read_text())
    result["driver_diagnostics"] = audit.drivers(text, (work/"strict.log").read_text())
    run(work, "yosys", "-qp", "read_verilog unpacked.v; hierarchy -check -top Chip; "
        "proc; check -assert; scc -expect 0; write_verilog -noattr reexport.v", log="structural.log")
    result["sha256"] = {name: digest(work/name) for name in (
        "Peripheral.xdl", "BoardIo.xdl", "UartTx.xdl", "Fifo2.xdl", "pins.sv", "bench.sv",
        "stimulus.txt", "events.jsonl", "dut.sv", "board.pcf", "pins.bin", "unpack.asc", "socket.v")}
    return result


def simulate(work, label, *sources, physical=False):
    define = "-DBITSTREAM" if physical else "-DNO_ICE40_DEFAULT_ASSIGNMENTS"
    run(work, "iverilog", "-g2012", define, "-s", "tb", "-o", label, *sources, "bench.sv")
    output = run(work, "vvp", label)
    (work/f"{label}.log").write_text(output)
    return oracle.check(output)


def nominal(work, model):
    run(work, "yosys", "-qp", "read_json routed.json; rename top Pins; write_verilog -noattr routed.v")
    (work/"init.sv").write_text(audit.io_model(model.read_text()))
    views = dict(rtl=("dut.sv", "pins.sv", model), mapped=("mapped.v", model),
                 routed=("routed.v", "init.sv"))
    for key, sources in views.items():
        failure = simulate(work, key, *sources)
        require(not failure, f"{key}: {failure}")
    hashes = {k: digest(work/f"{k}.log") for k in (*views, "decoded")}
    require(len(set(hashes.values())) == 1, "different simulation traces")
    # Record original tool behavior separately from all accepted results.
    raw = simulate(work, "raw", "routed.v", model)
    export = simulate(work, "reexport", "reexport.v", physical=True)
    stripped, n = re.subn(r"^module SB_GB\b.*?^endmodule", "", model.read_text(), flags=re.M | re.S)
    require(n == 1, "missing SB_GB model")
    try:
        audit.coverage({"clock": {"type": "SB_GB"}}, stripped)
    except ValueError as error:
        require(str(error) == "missing behavior for SB_GB", str(error))
    else:
        raise ValueError("unmodeled global buffer accepted")
    (work/"missing.sv").write_text(stripped)
    missing = subprocess.run(["iverilog", "-g2012", "-DNO_ICE40_DEFAULT_ASSIGNMENTS", "-s", "tb",
                              "-o", "missing", "routed.v", "missing.sv", "bench.sv"], cwd=work,
                             text=True, capture_output=True, timeout=30)
    require(missing.returncode and "Unknown module type: SB_GB" in missing.stderr,
            "unmodeled global buffer elaborated")
    (work/"missing.log").write_text(missing.stderr)
    return dict(trace_sha256=hashes, io_model_sha256=digest(work/"init.sv"),
                missing_SB_GB="rejected by coverage and Icarus",
                raw_first_mismatch=raw, reexport_first_mismatch=export)


def replay(out):
    """Only the archived configuration and a fixed external socket are needed."""
    saved = json.loads((HERE/"results.json").read_text())["cases"]
    for case, _, _, expected in CASES:
        work = out/case
        work.mkdir()
        shutil.copyfile(HERE/"bench.sv", work/"bench.sv")
        oracle.prepare(work)
        (work/"pins.bin").write_bytes(gzip.decompress((HERE/f"{case}.bin.gz").read_bytes()))
        hashes = saved[case]["sha256"]
        for name in ("bench.sv", "stimulus.txt", "pins.bin"):
            require(digest(work/name) == hashes[name], f"stale {case} {name}")
        text = unpack(work)
        diagnostics = audit.drivers(text, (work/"strict.log").read_text())
        require(diagnostics == saved[case]["driver_diagnostics"], "different decoded drivers")
        for name in ("unpack.asc", "socket.v"):
            require(digest(work/name) == hashes[name], f"different {case} {name}")
        failure = simulate(work, "decoded", "socket.v", physical=True)
        require(failure == saved[case]["decoded_first_mismatch"] == expected and
                digest(work/"decoded.log") == hashes["decoded.log"], f"wrong {case} trace")
        observation = failure or oracle.receive((work/"decoded.log").read_text())
        print(case, json.dumps(observation, sort_keys=True))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--compiler", type=Path)
    mode.add_argument("--replay", action="store_true", help="only decode and test the saved bitstreams")
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    require(not any(out.iterdir()), "use an empty output directory")
    if args.replay:
        replay(out)
        return
    compiler = args.compiler.resolve(strict=True)
    base, model, versions = tools(out, resolve(MANIFEST))
    versions["sha256"].update(compiler=digest(compiler), cells_sim=digest(model))
    results = dict(tools=versions, seed=41, steps=oracle.STEPS, events=3*oracle.STEPS,
                   observations_per_view=3*oracle.STEPS+2, cases={})
    for case, div, swap, mismatch in CASES:
        work = out/case
        work.mkdir()
        prepare(work, compiler, div, swap)
        result = build(work, base, model)
        failure = simulate(work, "decoded", "socket.v", physical=True)
        require(failure == mismatch, f"{case} decoded first mismatch: {failure}")
        image = gzip.compress((work/"pins.bin").read_bytes(), mtime=0)
        (out/f"{case}.bin.gz").write_bytes(image)
        result["sha256"]["decoded.log"] = digest(work/"decoded.log")
        result["decoded_first_mismatch"] = failure
        if case == "nominal":
            result.update(nominal(work, model))
            result["uart"] = oracle.receive((work/"decoded.log").read_text())
        results["cases"][case] = result
    require(len({r["sha256"]["pins.bin"] for r in results["cases"].values()}) == 3,
            "negative tests reused bitstream")
    report = json.dumps(results, sort_keys=True, indent=2) + "\n"
    (out/"results.json").write_text(report)
    print(report, end="")


if __name__ == "__main__":
    main()
