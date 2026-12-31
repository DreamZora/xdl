"""Replay each emitted design, flattened generic netlist, HX1K map and decoded bitstream."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from functools import partial
import json
from pathlib import Path
import shutil
from tempfile import mkdtemp

from xumi_tools.project import build, digest, encoded
from xumi_tools.resources.synthesis import mapped_counts
from ..stage7a.runner import check_hierarchy, check_ports
from ..stage8a.small import check_cells
from ..stage11.flow import MANIFEST, resolve, tools
from ..stage30c.measure import load, run
from ..stage33b.audit import require
from ..stage40b.run import READ
from . import MODES, command, prepare
from .traffic import rows

HERE = Path(__file__).resolve().parent
TOP = "Twin"
INPUTS = dict(rst=1, advance=2, valid=2, words=16)
OUTPUTS = dict(codes=16, mirror=16, preview=10, ready=2, saved=16)
SYNTH = "synth -top Twin -flatten -noabc; check -assert; scc -expect 0; "


def stimulus(work, rows):
    require(rows and rows[0]["inputs"]["rst"] == 1, "trace must begin with reset")
    with (work/"stim.txt").open("w") as f:
        for row in rows:
            pins = row["inputs"]
            require(set(pins) == INPUTS.keys(), "bad input pins")
            print(*(f"{pins[p]:x}" for p in INPUTS), file=f)
    shutil.copyfile(HERE/"bench.sv", work/"bench.sv")


def observations(rows):
    for cycle, row in enumerate(rows, 1):
        if cycle > 1:
            yield cycle, 0, row["before"]
        yield cycle, 1, row["expect"]


def check(log, rows):
    for line, (cycle, phase, want) in zip(log.splitlines(), observations(rows), strict=True):
        number, edge, *fields = line.split()
        pins = {k: int(v, 16) for k, v in zip(OUTPUTS, fields, strict=True)}
        require((int(number), int(edge), pins) == (cycle, phase, want),
                f"cycle {cycle} phase {phase}, got {line}, expected {want}")


def replay(work, rows, design, *, bench="bench.sv", model=None):
    opts = ["-DNO_ICE40_DEFAULT_ASSIGNMENTS", model] if model else []
    run(work, "iverilog", "-g2012" if design.endswith(".sv") else "-g2001", "-tnull", *opts, design)
    run(work, "iverilog", "-g2012", "-s", "bench", "-o", "sim", *opts, design, bench)
    log = run(work, "vvp", "sim")
    (work/(design+".log")).write_text(log)
    check(log, rows)
    return digest(work/(design+".log"))


def topology(module):
    """Trace every delay bit to its lane's advance, input and masked output."""
    check_ports(module, dict(clk=1, **INPUTS), OUTPUTS)
    ports = {n: p["bits"] for n, p in module["ports"].items()}
    counts = mapped_counts(module["cells"], dict(state_bits=36))
    require(counts["flops"] == 36 and not counts["latches"], "unexpected state")
    require(ports["codes"] == ports["mirror"], "redundant encoder not shared")
    flops, gates = {}, {}
    for cell in module["cells"].values():
        p = cell["connections"]
        if cell["type"] == "$_SDFFE_PP0P_":
            require(p["C"] == ports["clk"] and p["R"] == ports["rst"], "wrong clock or reset")
            flops[p["D"][0]] = (p["Q"][0], p["E"][0])
        elif "Y" in p:
            gates[p["Y"][0]] = cell["type"], p
    require(len(flops) == 36, "missing or aliased data inputs")
    seen = set()
    for lane in range(2):
        lo = lane*8
        advance, ready = ports["advance"][lane], ports["ready"][lane]
        code = ports["codes"][lo:lo+8]
        require(code[:4] == ports["preview"][lane*5:lane*5+4], "unexpected preview duplication")
        for bit, src in enumerate(code + [ports["valid"][lane]]):
            for _ in range(2):
                require(src in flops, "missing pipeline stage")
                src, enable = flops[src]
                require(enable == advance and src not in seen, "shared state or wrong advance")
                seen.add(src)
            if bit == 8:
                require(src == ready, "wrong valid output")
                continue
            kind, pins = gates[ports["saved"][lo+bit]]
            if kind == "$_MUX_":
                require(pins["S"] == [ready] and pins["B"] == [src] and pins["A"] == ["0"],
                        "wrong data mux")
            else:
                require(kind == "$_AND_" and set(pins["A"]+pins["B"]) == {src, ready},
                        "wrong data mask")
    require(len(seen) == 36, "overlapping stages")
    return counts


def export(work, compiler, mode):
    manifest = prepare(work, mode)
    build(manifest, compiler, write_lock=True)
    locked = build(manifest, compiler, locked=True)
    cmd = command(compiler, mode)
    run(work, *cmd, "--emit", "netmap", "-o", "map.json")
    meta = load(work/"map.json")
    graph = {name: {key: inst["definition"] for key, inst in node["instances"].items()}
             for name, node in meta["definitions"].items()}
    require(meta["top"] == TOP and all(digest(work/p) == h for p, h in meta["sources"].items()),
            "wrong top or source")
    verify = [*cmd, "--verify-map", "map.json"]
    for fmt in READ:
        (work/fmt).mkdir()
        path = f"{fmt}/dut.{fmt}"
        run(work, *cmd, "--emit", fmt, "-o", path)
        if fmt in ("sv", "v"):
            require((work/path).read_text() == locked.artifacts[fmt], "project/CLI outputs differ")
        verify.extend(["--verify-"+fmt, path])
    result = json.loads(run(work, *verify))
    require(result["ok"] and set(result["verified"]) == {"map", *READ}, "unverified outputs")
    return graph


def generic(work, fmt, graph, trace):
    stimulus(work, trace)
    name = "dut."+fmt
    read = f"{READ[fmt]} {name}"
    header = read+"; hierarchy -check -top Twin; "
    direct = fmt in ("rtlil", "gates")
    raw = "raw.v" if direct else name
    convert = "write_verilog -noattr raw.v" if direct else "proc"
    run(work, "yosys", "-q", "-p", header+convert+"; check -assert; write_json raw.json")
    modules = load(work/"raw.json")["modules"]
    check_hierarchy(modules, graph, netlist=True)
    check_ports(modules[TOP], dict(clk=1, **INPUTS), OUTPUTS)
    primitives = [cell for m in modules.values() for cell in m["cells"].values()
                  if cell["type"] not in modules]
    if direct:
        check_cells(fmt, [c["type"] for c in primitives])
        if fmt == "gates":
            require(all(len(p) == 1 for c in primitives for p in c["connections"].values()),
                    "multi-bit gate pin")
    # Two physical instances share exactly one 18-bit XDelay definition.
    delay = "std$queues$$XDelay$W$8$N$2"
    states = {n: sum(len(c["connections"].get("Q", ())) for c in m["cells"].values())
              for n, m in modules.items()}
    require({n: w for n, w in states.items() if w} == {delay: 18}, "wrong raw state")
    before = replay(work, trace, raw)
    run(work, "yosys", "-q", "-p",
        header+SYNTH+"write_json generic.json; write_verilog -noattr generic.v")
    flat = load(work/"generic.json")["modules"]
    require(set(flat) == {TOP}, "unflattened design")
    counts = topology(flat[TOP])
    after = replay(work, trace, "generic.v")
    require(before == after, "generic trace changed")
    return dict(output=digest(work/name), generic=digest(work/"generic.v"),
                counts=counts, before=before, after=after)


def main():
    from .route import route

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--jobs", type=int, choices=range(1, 9), default=2)
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    compiler = args.compiler.resolve(strict=True)
    base = Path("target/stage47f")
    base.mkdir(parents=True, exist_ok=True)
    root = Path(mkdtemp(dir=base, prefix="hardware-")).resolve()
    print(root, flush=True)
    target = resolve(MANIFEST)
    cmd, model, identity = tools(root, target)
    identity.update(model=digest(model), chipdb=target.device.config["chipdb_sha256"])
    report = dict(compiler=digest(compiler), tools=identity, bench=digest(HERE/"bench.sv"),
                  synth=SYNTH, cases={})

    def case(mode):
        work = root/mode
        graph = export(work, compiler, mode)
        trace = rows(mode)
        result = dict(samples=len(trace)*2-1, oracle=digest(work/"rows.jsonl"),
                      lock=digest(work/"xumi.lock"), netmap=digest(work/"map.json"), formats={})
        for fmt in READ:
            sub = work/fmt
            record = generic(sub, fmt, graph, trace)
            record["hx1k"] = hx = route(sub, f"{READ[fmt]} dut.{fmt}", cmd, model,
                                         partial(replay, sub, trace))
            require(hx["mapped_trace"] == hx["decoded_trace"] == record["before"],
                    f"{mode}/{fmt} device mismatch")
            result["formats"][fmt] = record
            print(mode, fmt, hx["packed"]["ICESTORM_LC"], "LC", hx["period_ps"], "ps", flush=True)
        return mode, result

    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        report["cases"] = dict(pool.map(case, MODES))
    require(report["compiler"] == digest(compiler), "compiler changed")
    require(len({digest(root/m/f/"stim.txt") for m in MODES for f in READ}) == 1, "stimulus changed")
    (root/"hardware.json").write_bytes(encoded(report))
    if args.compare:
        archived = load(HERE/"hardware.json")
        print("different compiler build", archived["compiler"] != report["compiler"])
        archived["compiler"] = report["compiler"]
        require(report == archived, "changed source, netlist, behavior, device, paths or external tools")


if __name__ == "__main__":
    main()
