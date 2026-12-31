"""Replay the speculative-queue Dispatch with the original 40b pins and oracle."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from itertools import product
from pathlib import Path
import shutil
from tempfile import mkdtemp

from xumi_tools.project import digest, encoded
from xumi_tools.resources.synthesis import mapped_counts
from ..stage30c.measure import load, run
from ..stage40b import HERE as PRIOR, reference, require, schedule
from ..stage40b.run import (FAULTS, READ, SYNTH, export, fault_target, inputs, interpreter, replay)
from ..stage41b import HERE as CANDIDATE

HERE = Path(__file__).resolve().parent
DESIGN = CANDIDATE/"Dispatch.xum"


def caller(fault):
    text = DESIGN.read_text()
    if fault:
        old, new = FAULTS[fault]
        require(text.count(old) == 1, "obsolete Dispatch mutation")
        text = text.replace(old, new)
    return text


def hardware(work, fmt, expected, lag, target):
    name = "dut."+fmt
    read = f"{READ[fmt]} {name}; hierarchy -check -top Dispatch; "
    direct = fmt in ("rtlil", "gates")
    raw = fmt+".raw.v" if direct else name
    inspect = f"write_verilog -noattr {raw}" if direct else "proc"
    # Do not load a design back into a process that has already exported it.
    run(work, "yosys", "-q", "-p", read+inspect+"; check -assert; write_json raw.json")
    modules = load(work/"raw.json")["modules"]
    bits = {kind: sum(len(c["connections"].get("Q", [])) for c in module["cells"].values()
                      if c["type"] not in modules) for kind, module in modules.items()}
    require(bits == {"Dispatch": 2*3 + 4*83 + 4*17 + 4, "Probe$W$65": 205 if lag == 2 else 271},
            f"unexpected raw state {fmt} {bits}")
    before = replay(work, raw, expected, target, lag)
    netlist, cells = fmt+".mapped.v", fmt+".json"
    run(work, "yosys", "-q", "-p", read+SYNTH+f"write_json {cells}; write_verilog -noattr {netlist}")
    after = replay(work, netlist, expected, target, lag)
    modules = load(work/cells)["modules"]
    require(set(modules) == {"Dispatch"}, "unexpected remaining hierarchy")
    counts = mapped_counts(modules["Dispatch"]["cells"], dict(state_bits=sum(bits.values())))
    require(not counts["latches"], "unexpected latch")
    if not target:
        require(counts["flops"] == {2: 598, 3: 681}[lag], f"unexpected state {counts}")
    return dict(before=before, after=after, source=digest(work/name), netlist=digest(work/netlist),
                counts=counts, raw_bits=bits)


def compare(case, prior):
    for key in ("lag", "cycles", "stats", "first"):
        require(case[key] == prior[key], f"changed 40b {key}")
    for file in ("Probe.xum", "bench.sv", "stim.txt", "events.jsonl"):
        require(case["files"][file] == prior["files"][file], f"changed 40b {file}")
    for fmt in READ:
        now, old = case["hardware"][fmt], prior["hardware"][fmt]
        require(now["before"] == now["after"] == old["before"] == old["after"],
                f"{fmt} changed observed outputs")
        if not case["first"]:
            require(now["counts"]["flops"] == old["counts"]["flops"]+4,
                    f"expected four additional active bits in {fmt}")


def measure(work, compiler, rows, expected, stats, lag, fault):
    target = fault_target(rows, lag, fault)
    if target:
        rows, expected = rows[:target["cycle"]], expected[:target["event"]]
    inputs(work, rows, lag, None)
    (work/"Dispatch.xum").write_text(caller(fault))
    cmd = export(work, compiler, lag)
    first = interpreter(work, cmd, expected)
    require(first == target, f"unexpected interpreter difference {lag} {fault} {first}")
    results = {fmt: hardware(work, fmt, expected, lag, target) for fmt in READ}
    files = {f: digest(work/f) for f in
             ("Dispatch.xum", "Probe.xum", "bench.sv", "map.json", "stim.txt", "events.jsonl")}
    return dict(first=first, lag=lag, cycles=len(rows), stats=stats if not fault else None,
                hardware=results, files=files)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--compare", action="store_true")
    parser.add_argument("--jobs", type=int, default=2)
    args = parser.parse_args()
    base = Path("target/stage41proof")
    base.mkdir(parents=True, exist_ok=True)
    root = Path(mkdtemp(dir=base, prefix="run-")).resolve()
    print(root, flush=True)
    compiler = args.compiler.resolve(strict=True)
    tools = dict(xumi=compiler, **{k: Path(shutil.which(k)) for k in ("iverilog", "vvp", "yosys")})
    identities = {k: digest(p) for k, p in tools.items()}
    prior = load(PRIOR/"results.json")
    rows = schedule()
    oracle = {lag: reference(rows, lag) for lag in (2, 3)}

    def exercise(pair):
        lag, fault = pair
        name = f"{lag}-{fault or 'normal'}"
        result = measure(root/name, compiler, rows, *oracle[lag], lag, fault)
        compare(result, prior["cases"][name])
        print(name, result["first"] or result["stats"], flush=True)
        return name, result

    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        cases = dict(pool.map(exercise, product(oracle, (None, *FAULTS))))
    require(identities == {k: digest(p) for k, p in tools.items()}, "changed tools")
    report = dict(cases=cases, tools=identities, synth=SYNTH)
    (root/"hardware.json").write_bytes(encoded(report))
    if args.compare:
        archived = load(HERE/"hardware.json")
        print("different compiler build", archived["tools"]["xumi"] != identities["xumi"])
        archived["tools"]["xumi"] = identities["xumi"]
        require(report == archived, "hardware, faults, pins, oracle or external tools changed")


if __name__ == "__main__":
    main()
