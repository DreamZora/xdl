"""Bind the FixedPipe hardware replay to the exact source, parameters and oracle."""
import argparse
import json
from pathlib import Path
import shutil
from tempfile import mkdtemp

from xumi_tools.project import build, digest, encoded
from xumi_tools.resources.synthesis import mapped_counts
from ..baselines.fixed import GRAPH, INPUTS, OUTPUTS, SOURCES
from ..evidence import read_bytes
from ..stage7a.runner import check_hierarchy, check_ports
from ..stage8a.small import ALLOWED
from ..stage30c.measure import load, run
from ..stage40b.run import READ
from . import HERE, REVISION
from .project import generate

SYNTH = "synth -flatten -top FixedPipe -noabc; check -assert; scc -expect 0; "
STATE = {3: {"FixedPipe": 86, "Mul8": 0}, 4: {"FixedPipe": 119, "Mul8": 16}}


def stimulus(work):
    events = [json.loads(line) for line in (work/"events.jsonl").read_text().splitlines()]
    # Both events of a cycle have identical data, only the clock toggles.
    if not events or len(events) % 2 or events[0]["inputs"]["rst"] != 1:
        raise ValueError("expected full cycles beginning with synchronous reset")
    with (work/"stim.txt").open("w") as stream:
        for even, odd in zip(events[::2], events[1::2], strict=True):
            pins = {pin: even["inputs"][pin] for pin in INPUTS}
            if even["inputs"] != dict(pins, clk=0) or odd["inputs"] != dict(pins, clk=1):
                raise ValueError("inconsistent clock pair")
            print(*(f"{n:x}" for n in pins.values()), file=stream)
    return [e["expect"] for e in events[1:]]


def check(log, expected):
    for event, (line, want) in enumerate(zip(log.splitlines(), expected, strict=True), 2):
        number, *values = line.split()
        pins = {k: int(v, 16) for k, v in zip(OUTPUTS, values, strict=True)}
        if int(number) != event or pins != want:
            raise ValueError(f"event {event}: {line}, expected {want}")


def replay(work, design, expected):
    mode = "-g2012" if design.endswith(".sv") else "-g2001"
    run(work, "iverilog", mode, "-tnull", design)
    run(work, "iverilog", "-g2012", "-s", "bench", "-o", "sim", design, "bench.sv")
    log = run(work, "vvp", "sim")
    (work/(design+".log")).write_text(log)
    check(log, expected)
    return digest(work/(design+".log"))


def hardware(work, fmt, stages, expected):
    source = "dut."+fmt
    header = f"{READ[fmt]} {source}; hierarchy -check -top FixedPipe; "
    direct = fmt in ("rtlil", "gates")
    raw = fmt+".raw.v" if direct else source
    convert = "write_verilog -noattr "+raw if direct else "proc"
    run(work, "yosys", "-q", "-p", header+convert+"; check -assert; write_json raw.json")
    modules = load(work/"raw.json")["modules"]
    check_hierarchy(modules, GRAPH, netlist=True)
    check_ports(modules["FixedPipe"], dict(clk=1, **INPUTS), OUTPUTS)
    cells = [c for mod in modules.values() for c in mod["cells"].values() if c["type"] not in modules]
    if direct:
        extra = "$dff" if fmt == "rtlil" else "$_DFF_P_"
        unexpected = {c["type"] for c in cells} - ALLOWED[fmt] - {extra}
        if unexpected:
            raise ValueError(f"{fmt}: unexpected cells {unexpected}")
        if fmt == "gates" and any(len(p) != 1 for c in cells for p in c["connections"].values()):
            raise ValueError("multi-bit gate pin")
    state = {name: sum(len(c["connections"].get("Q", [])) for c in module["cells"].values()
                       if c["type"] not in modules) for name, module in modules.items()}
    if state != STATE[stages]:
        raise ValueError(f"{fmt}: unexpected raw state {state}")
    before = replay(work, raw, expected)
    # Keep all conversion and inspection out of the fresh synthesis process.
    mapped = fmt+".mapped.v"
    run(work, "yosys", "-q", "-p",
        header+SYNTH+f"write_json {fmt}.json; write_verilog -noattr {mapped}")
    modules = load(work/(fmt+".json"))["modules"]
    check_hierarchy(modules, {"FixedPipe": {}}, netlist=True)
    check_ports(modules["FixedPipe"], dict(clk=1, **INPUTS), OUTPUTS)
    counts = mapped_counts(modules["FixedPipe"]["cells"], dict(state_bits=sum(state.values())))
    if counts["latches"] or counts["state_minus_estimate"]:
        raise ValueError(f"{fmt}: unexpected mapped state {counts}")
    after = replay(work, mapped, expected)
    return dict(before=before, after=after, output=digest(work/source),
                mapped=digest(work/mapped), raw_bits=state, counts=counts)


def prepare(root, compiler, name):
    work = root/name
    original = name == "original"
    stages = 3 if original else int(name)
    lock = project = None
    if original:
        work.mkdir()
        for source in SOURCES:
            (work/Path(source).name).write_bytes(read_bytes(REVISION, source))
        shutil.copyfile(root/"3/events.jsonl", work/"events.jsonl")
        lib = "Mul8.xum"
    else:
        manifest = generate(work, stages)
        build(manifest, compiler, events=True, write_lock=True)
        project = build(manifest, compiler, events=True, locked=True)
        lock = digest(work/"xumi.lock")
        lib = "mul/Mul8.xum"
    cmd = [compiler, "FixedPipe.xum", "--lib", lib]
    if not original:
        cmd += ["-P", f"STAGES={stages}"]
    run(work, *cmd, "--emit", "netmap", "-o", "map.json")
    meta = load(work/"map.json")
    check_hierarchy(meta["definitions"], GRAPH)
    sources = {p: digest(work/p) for p in ("FixedPipe.xum", lib)}
    parameters = {} if original else {"STAGES": stages}
    if (meta["paths"] != {"FixedPipe": "FixedPipe", "FixedPipe.mul": "Mul8"}
            or meta["definitions"]["FixedPipe"]["parameters"] != parameters
            or meta["sources"] != sources):
        raise ValueError(f"{name}: unbound source or parameters")
    verify = [*cmd, "--verify-map", "map.json"]
    for fmt in READ:
        path = "dut."+fmt
        run(work, *cmd, "--emit", fmt, "-o", path)
        if project and fmt in ("sv", "v") and project.artifacts[fmt] != (work/path).read_text():
            raise ValueError(f"{fmt}: standalone and locked project outputs differ")
        verify.extend(["--verify-"+fmt, path])
    result = json.loads(run(work, *verify))
    if not result["ok"] or set(result["verified"]) != {"map", *READ}:
        raise ValueError(f"unverified outputs {result}")
    shutil.copyfile(HERE/"bench.sv", work/"bench.sv")
    expected = stimulus(work)
    formats = {fmt: hardware(work, fmt, stages, expected) for fmt in READ}
    return dict(sources=sources, parameters=parameters, lock=lock, netmap=digest(work/"map.json"),
                events=digest(work/"events.jsonl"), samples=len(expected), formats=formats)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    base = Path("target/stage41bind")
    base.mkdir(parents=True, exist_ok=True)
    root = Path(mkdtemp(dir=base, prefix="run-")).resolve()
    print(root, flush=True)
    compiler = args.compiler.resolve(strict=True)
    tools = dict(xumi=compiler, **{k: Path(shutil.which(k)) for k in ("iverilog", "vvp", "yosys")})
    inputs = {k: digest(p) for k, p in tools.items()}
    cases = {}
    for name in ("3", "4", "original"):
        case = cases[name] = prepare(root, compiler, name)
        print(name, case["samples"], "samples per pass",
              {fmt: hw["counts"]["flops"] for fmt, hw in case["formats"].items()}, flush=True)
    if len({digest(root/name/"stim.txt") for name in cases}) != 1:
        raise ValueError("changed stimulus across pipeline variants")
    if inputs != {k: digest(p) for k, p in tools.items()}:
        raise ValueError("changed tool during hardware replay")
    report = dict(tools=inputs, synth=SYNTH, bench=digest(HERE/"bench.sv"), cases=cases)
    (root/"hardware.json").write_bytes(encoded(report))
    if args.compare:
        prior = load(HERE/"hardware.json")
        print("different compiler build", prior["tools"]["xumi"] != inputs["xumi"])
        prior["tools"]["xumi"] = inputs["xumi"]
        if report != prior:
            raise ValueError("hardware, source, oracle, dependency lock or external tool changed")


if __name__ == "__main__":
    main()
