"""Local N5 combinational checks. Only summaries leave the build directory."""
import argparse
import json
from pathlib import Path
import re
import subprocess
from time import perf_counter_ns
from types import SimpleNamespace

from ..syntax.check import simulate
from ..syntax.verify_rtl import run, write_dut, yosys_read
from ..stage7a.runner import check_ports
from .build import FIXTURE, ROOT, digest, environment, unit
from .overlay import one
from .vectors import INTERFACE, MODULES, WORK, export

FAULTS = {
    "bank": ("slice(addr, 13, 9)", "slice(addr, 12, 8)"),
    "mask": ("count > 6", "count > 7"),
    "dot": ("enabled = bit_at(active, 6)", "enabled = bit_at(active & 191, 6)"),
    "sum": ("include_partial ? b : 0", "include_partial ? 0 : b"),
    "dc": ("current +% stride", "current +% 1"),
    "wt": ("60, 3) +% 1", "60, 3) +% 2"),
    "dl": ("sum -% span", "sum +% span"),
}


def replay(binary, key, engine, count, *, mutation=False):
    folder = WORK/key
    top = MODULES[key]
    args = [binary, *unit(top)[1:]]
    if mutation:
        changed = folder/(top+".xdl")
        changed.write_text(one((FIXTURE/args[1]).read_text(), *FAULTS[key]))
        args[1] = changed
    trace = folder/(engine+("-fault" if mutation else "")+".jsonl")
    start = perf_counter_ns()
    with trace.open("wb") as out:
        p = subprocess.run([*args, "--sim", folder/"vectors.jsonl", "--batch-size", "256",
                            "--engine", engine], stdout=out, stderr=subprocess.PIPE, text=True,
                           cwd=FIXTURE, timeout=300)
    elapsed = perf_counter_ns()-start
    if mutation:
        loc = re.search(r":(\d+):\d+: E_MISMATCH: sample (\d+) phase=after signal=(\w+)", p.stderr)
        if p.returncode == 0 or not loc:
            raise ValueError(f"{key} did not diagnose fault: {p.stderr[:500]}")
        row = int(loc[2])
        with (folder/"where.txt").open() as src:
            tick, instance = next(line for idx, line in enumerate(src, 1) if row == idx).split()
        return dict(line=int(loc[1]), sample=row, pin=loc[3], instance=instance,
                    tick=None if tick == "-" else int(tick))
    if p.returncode:
        raise ValueError(p.stderr[:500])
    with trace.open("rb") as out:
        out.seek(max(0, trace.stat().st_size-256))
        result = json.loads(out.readlines()[-1])
    if result != dict(checked=count, engine=engine, samples=count, status="ok"):
        raise ValueError(result)
    return elapsed


def hardware(binary, key, vectors, target):
    work = WORK/key
    top = MODULES[key]
    inputs, outputs = INTERFACE[key]
    case = SimpleNamespace(inputs=inputs, outputs=outputs, domains={}, name=top, latch=None)
    data = subprocess.check_output([binary, *unit(top)[1:], "--emit", target], cwd=FIXTURE, timeout=60)
    if target in ("v", "sv"):
        write_dut(work, data.decode(), target)
        simulate(work, case, vectors, target)
        read = yosys_read(target)
    else:
        (work/"dut.il").write_bytes(data)
        read = "read_rtlil dut.il"
    run(work, "yosys", "-q", "-p",
        f"{read}; hierarchy -check -top {top}; proc; check -assert; write_verilog -noattr raw.v; "
        f"synth -flatten -noabc -top {top}; check -assert; scc -expect 0; write_json net.json; "
        "write_verilog -noattr net.v", timeout=90)
    net = json.loads((work/"net.json").read_text())["modules"][top]
    check_ports(net, inputs, outputs)
    if any("DFF" in cell["type"] or "LATCH" in cell["type"] for cell in net["cells"].values()):
        raise ValueError(f"{top}: unexpected state")
    for name in (["net.v"] if target in ("v", "sv") else ["raw.v", "net.v"]):
        write_dut(work, (work/name).read_text(), "v")
        simulate(work, case, vectors, "v", simulation_timeout=90)
    return dict(bytes=len(data), cells=len(net["cells"]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=ROOT/"target/n4a-tools/xumi")
    parser.add_argument("--orc", type=Path, default=ROOT/"target/n4a-tools/orc/release/xumi")
    args = parser.parse_args()
    environment()
    counts = export()
    timings = {}
    report = dict(compiler=digest(args.compiler), orc=digest(args.orc), units={})
    for key, top in MODULES.items():
        count = counts[key]
        folder = WORK/key
        engines = dict(interpreter=args.compiler.resolve(), orc=args.orc.resolve())
        timings[key] = {e: replay(binary, key, e, count) for e, binary in engines.items()}
        fault = replay(engines["interpreter"], key, "interpreter", count, mutation=True)
        if fault != replay(engines["orc"], key, "orc", count, mutation=True):
            raise ValueError(f"{top} engines disagree on source fault")
        rows = {1, count, fault["sample"]}
        rows.update(range(1, count+1, max(1, count//128)))
        vectors = []
        with (folder/"vectors.jsonl").open() as src:
            for idx, line in enumerate(src, 1):
                if idx in rows:
                    v = json.loads(line)
                    vectors.append((v["inputs"], v["expect"]))
        outputs = {fmt: hardware(engines["interpreter"], key, vectors, fmt)
                   for fmt in ("sv", "v", "rtlil", "gates")}
        report["units"][top] = dict(samples_per_engine=count, fault=fault, hardware_samples=len(rows),
                                    vectors=digest(folder/"vectors.jsonl"), hardware=outputs)
        print(top, count, fault["sample"], len(rows), flush=True)
    (WORK/"times-ns.json").write_text(json.dumps(timings, indent=2)+"\n")
    (WORK/"results.json").write_text(json.dumps(report, sort_keys=True, indent=2)+"\n")


if __name__ == "__main__":
    main()
