"""Build three sizes using the same HX1K socket and fixed release tools."""
from collections import Counter
import json
import re
import subprocess

from ..stage33b.__main__ import digest, run
from ..stage33b.audit import declarations
from ..stage36a.audit import elaborated
from .shared import HERE, check, prepare, require


def pinout(work, depth):
    bits = (depth-1).bit_length()
    lines = (HERE/"pins.pcf").read_text().splitlines()
    pins = [p for p in lines if "addr" not in p or int(p.split("[")[1].split("]")[0]) < bits]
    require(len(pins) == len({p.split()[-1] for p in pins}) == 68 + 2*bits, "bad pin count")
    (work/"pins.pcf").write_text("\n".join(pins)+"\n")


def simulate(work, label, model, counts):
    design = {"sv": "ram.sv", "internal": "routed.v"}.get(label, label+".v")
    lib = [model] if counts else []
    program = label+".vvp"
    bench = {"chip": "socket.sv", "internal": "internal.sv"}.get(label, "bench.sv")
    run(work, "iverilog", "-g2012", "-DNO_ICE40_DEFAULT_ASSIGNMENTS", "-s", "tb",
        "-o", program, design, *lib, bench, log=label+".warnings")
    warnings = (work/(label+".warnings")).read_text().splitlines()
    expected = (["output port q is coerced to inout.", "output port delayed is coerced to inout."]
                if label in ("routed", "internal") else [])
    require(sorted(line.split("warning: ")[-1] for line in warnings) == sorted(expected), warnings[:3])
    require(elaborated(work/program) == counts, "wrong active primitives")
    raw = subprocess.check_output(["vvp", program], cwd=work, text=True, timeout=600)
    (work/(label+".log")).write_text(raw)
    return raw


def replay(work, label, depth, model, counts):
    return check(simulate(work, label, model, counts), depth)


def build(work, depth, variant, compilers, base, model):
    work.mkdir()
    kind, fmt = variant.split("_")
    compiler = compilers[variant if kind == "forward" else "default"]
    counts = prepare(work, depth, kind == "manual")
    pinout(work, depth)
    cmd = [compiler, "Ram.xdl", "--image", "DATA=data.hex"]
    log = run(work, *cmd, "--sim", "checks.jsonl")
    require(json.loads(log.splitlines()[-1]) == dict(status="ok", engine="interpreter",
            samples=counts["cycles"], checked=counts["cycles"]), "interpreter mismatch")
    ext = "sv" if fmt == "sv" else "rtlil"
    design = "ram."+fmt
    run(work, *cmd, "--emit", ext, "-o", design)
    run(work, *cmd, "--emit", "netmap", "-o", "map.json")
    verified = json.loads(run(work, *cmd, "--verify-map", "map.json", "--verify-"+ext, design))
    require(verified["ok"] and verified["verified"] == ["map", ext], "missing netmap")
    reader = "read_verilog -sv ram.sv" if fmt == "sv" else "read_rtlil ram.il"
    if fmt == "il":
        run(work, "yosys", "-qp", reader+"; hierarchy -top Ram; check -assert; write_verilog -noattr il.v")
    src = replay(work, fmt, depth, model, {})
    script = reader+"; synth_ice40 -top Ram -device hx -json mapped.json; check -assert; write_verilog -noattr mapped.v"
    (work/"synth.log").write_text(run(work, "yosys", "-p", script, log="synth.err"))
    cells = json.loads((work/"mapped.json").read_bytes())["modules"]["Ram"]["cells"]
    mapped = dict(Counter(c["type"] for c in cells.values()))
    require(replay(work, "mapped", depth, model, mapped) == src, "mapped trace changed")
    result = dict(mapped=mapped, trace=src, sha256={f: digest(work/f) for f in (
        "Ram.xdl", "data.hex", "pins.pcf", "bench.sv", "checks.jsonl", "stimulus.txt", design)})
    require(counts["observations"] == src["observations"], "wrong sample count")
    over = sum(v for k,v in mapped.items() if k.startswith("SB_DFF")) > 1280
    run(work, *base, "--pcf", "pins.pcf", "--json", "mapped.json", "--seed", "41", "--placer", "heap",
        "--router", "router1", "--freq", "25", "--report", "timing.json", "--sdf", "delay.sdf",
        "--write", "routed.json", "--asc", "pins.asc", log="route.log", status=255 if over else 0)
    route = (work/"route.log").read_text()
    used = int(re.search(r"ICESTORM_LC:\s+(\d+)/\s+1280", route)[1])
    result["LC"] = used
    if over:
        require(used > 1280 and "no BELs remaining to implement cell type 'ICESTORM_LC'" in route
                and not (work/"pins.asc").exists(), "unexpected placement failure")
        result["placement"] = "failed"
        return result
    configured = json.loads((work/"routed.json").read_bytes())["modules"]["top"]["cells"]
    physical = dict(Counter(c["type"] for c in configured.values()))
    require(physical["ICESTORM_LC"] == used and physical.get("ICESTORM_RAM", 0) == mapped.get("SB_RAM40_4K", 0),
            "route resource mismatch")
    run(work, "yosys", "-qp", "read_json routed.json; rename top Ram; write_verilog -noattr routed.v")
    active = physical.copy()
    if "ICESTORM_RAM" in active:
        active["SB_RAM40_4K"] = active["ICESTORM_RAM"]
    result["raw_io"] = initial_output(work, model, active)
    run(work, "icepack", "pins.asc", "ram.bin")
    result["chip"] = decode(work, depth, model, mapped.get("SB_RAM40_4K", 0))
    require(result["chip"]["trace"] == src, "bitstream trace changed")
    result.update(placement="routed", physical=physical)
    return result


def initial_output(work, model, active):
    # As in 33b, an SB_IO output initially held at zero can remain X until
    # its first toggle. Preserve this failure; check all other values.
    raw = simulate(work, "routed", model, active)
    expected = (work/"mapped.log").read_text()
    unseen, count = set(range(32)), 0
    for line, target in zip(raw.splitlines()[:-1], expected.splitlines()[:-1], strict=True):
        actual = line.split()
        ref = target.split()
        require(actual[:2] == ref[:2] and len(actual) == 4, "bad raw IO event")
        bits = zip("".join(actual[2:]), "".join(ref[2:]), strict=True)
        for bit, (a, b) in enumerate(bits):
            if a == b:
                unseen.discard(bit)
            else:
                require(bit in unseen and a == "x" and b == "0", f"unexpected raw IO difference {line}")
                count += 1
    require(count and not unseen and raw.splitlines()[-1] == expected.splitlines()[-1],
            "review first-toggle behavior")
    return dict(first=raw.splitlines()[0], initial_unknown_bits=count, sha256=digest(work/"routed.log"))


def internal(work, depth, model, result):
    # Observe D_OUT_0 directly, without changing the SB_IO implementation.
    def bus(name):
        pins = [f"chip.\\{name}[{i}]$sb_io .D_OUT_0" for i in reversed(range(16))]
        return "{"+", ".join(pins)+"}"
    bench = (work/"bench.sv").read_text().replace("step, q, delayed);",
                                                f"step, {bus('q')}, {bus('delayed')});")
    (work/"internal.sv").write_text(bench)
    active = result["physical"].copy()
    if "ICESTORM_RAM" in active:
        active["SB_RAM40_4K"] = active["ICESTORM_RAM"]
    trace = replay(work, "internal", depth, model, active)
    require(trace == result["trace"], "different values at SB_IO inputs")
    return trace


def decode(work, depth, model, blocks):
    run(work, "iceunpack", "ram.bin", "decoded.asc")
    run(work, "icepack", "decoded.asc", "check.bin")
    require((work/"ram.bin").read_bytes() == (work/"check.bin").read_bytes(), "changed bitstream")
    chip = run(work, "icebox_vlog", "-D", "-d", "tq144", "-l", "-n", "Chip", "decoded.asc")
    (work/"raw.v").write_text(chip)
    (work/"chip.v").write_text(declarations(chip))
    pins = [line.split()[1:] for line in (work/"pins.pcf").read_text().splitlines()]
    signature = re.findall(r"\b(input|output) pin_(\d+)", chip)
    require(len(signature) == len(pins) and {p: direction for direction,p in signature} == {
        p: "output" if name.startswith(("delayed[", "q[")) else "input" for name,p in pins},
        "different pins")
    socket = ", ".join(f".pin_{p}({name})" for name,p in pins)
    bench = (work/"bench.sv").read_text().replace("Ram chip(.*);", f"Chip chip({socket});")
    (work/"socket.sv").write_text(bench)
    trace = replay(work, "chip", depth, model, {"SB_RAM40_4K": blocks} if blocks else {})
    return dict(trace=trace, sha256=digest(work/"ram.bin"), output_regs=chip.count("reg pin_"))
