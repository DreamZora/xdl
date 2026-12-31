"""Trace the same HX8K firmware through independent generic and device builds."""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
import re
import shutil

from experiments.verified_system.__main__ import build, decode, replay, run
from experiments.verified_system.check import cells, flip, memory_cells, validate
from experiments.verified_system.oracle import LIBS, memory, require

REVISION = "cedfa97192b44812fbfd8c58e09d8d1f2e4d8d8af6ada52eae6ffea8eb23ec27"
INPUTS = {
    "v": ("board.v", "read_verilog"),
    "sv": ("board.sv", "read_verilog -sv"),
    "rtlil": ("board.rtlil.il", "read_rtlil"),
    "gates": ("board.gates.il", "read_rtlil"),
}


def export(work, compiler):
    base = work / "v"
    args = [compiler, "Board.xum", *(a for f in LIBS for a in ("--lib", f.name)),
            "--image", "BOOT=boot.hex"]
    verify = []
    run(base, *args, "--emit", "netmap", "-o", "netmap.json")
    for fmt, (name, _) in INPUTS.items():
        path = work / fmt / name
        if fmt != "v":
            path.parent.mkdir()
            for item in ("board.pcf", "socket.pcf", "bench.v", "stimulus.txt"):
                shutil.copyfile(base / item, path.parent / item)
            run(base, *args, "--emit", fmt, "-o", path)
        verify.extend(("--verify-"+fmt, path))
    check = json.loads(run(base, *args, "--verify-map", "netmap.json", *verify))
    require(check["ok"] and check["top"] == "Board" and
            set(check["verified"]) == {"map", *INPUTS}, "incomplete netmap verification")
    return check


def simulate(work, name, mode):
    run(work, "iverilog", mode, "-s", "Board", "-tnull", name)
    run(work, "iverilog", mode, "-s", "tb", "-o", name+".vvp", name, "bench.v")
    text = run(work, "vvp", name+".vvp")
    (work / (name+".trace")).write_text(text)
    return validate(text)


def count(net):
    return Counter(c["type"] for c in net.values() if c["type"] != "$scopeinfo")


def phase(work):
    """Count actual mapped Q pins, not names or unused positions in a recoded FSM."""
    body = json.loads((work / "mapped.json").read_bytes())["modules"]["Board"]
    names = body["netnames"]
    bits = names["cpu.phase"]["bits"]
    driven = {bit for bit in bits if isinstance(bit, int)}
    drivers = {cell["connections"]["Q"][0]: cell["type"] for cell in body["cells"].values()
               if cell["type"].startswith("SB_DFF")}
    require(driven and driven <= drivers.keys(), "untraced control state")
    aliases = [n for n in ("cpu.accessing", "cpu.data_wait", "cpu.decoding", "cpu.executing",
                            "cpu.fetch_wait", "instruction", "retire")
               if n in names and names[n]["bits"][0] in driven]
    return dict(positions=bits, aliases=aliases, registers=Counter(drivers[b] for b in driven))


def gate_init(work):
    """Check every bit of the 256 words before device mapping obscures them."""
    body = json.loads((work / "raw.json").read_bytes())["modules"]["Fabric"]
    nets = body["netnames"]
    outputs = Counter(c["connections"]["Q"][0] for c in body["cells"].values()
                      if c["type"] == "$_DFFE_PP_")
    pins = []
    for i, word in enumerate(memory()):
        net = nets[f"xumi$memory${i}"]
        require(net["attributes"]["init"] == f"{word:032b}", f"gate RAM initial word {i}")
        pins.extend(net["bits"])
    require(len(set(pins)) == 8192 and Counter(pins) == outputs, "gate RAM storage flops")


def generic(work, fmt):
    name, reader = INPUTS[fmt]
    read = f"{reader} {name}; "
    if fmt in ("rtlil", "gates"):
        inspect = "write_json raw.json; " if fmt == "gates" else ""
        run(work, "yosys", "-qp", f"{read}hierarchy -check -top Board; check -assert; "
            f"{inspect}write_verilog -noattr raw.v", log="raw.log")
        if fmt == "gates":
            gate_init(work)
        name = "raw.v"
    before = simulate(work, name, "-g2012" if fmt == "sv" else "-g2005")
    run(work, "yosys", "-qp", read+"synth -top Board -flatten; check -assert; "
        "write_json generic.json; write_verilog -noattr generic.v", log="generic.log")
    types = count(cells(work / "generic.json", "Board"))
    ff = sum(n for k, n in types.items() if "DFF" in k)
    require(ff > 8192 and all(k.startswith("$_") for k in types), "unmapped generic cells")
    after = simulate(work, "generic.v", "-g2005")
    require(before == after, "changed generic trace")
    return dict(raw=before, synthesized=after, cells=types, registers=ff, logic=types.total()-ff)


def place(work, fmt, share):
    model = share / "yosys/ice40/cells_sim.v"
    mapped = cells(work / "mapped.json", "Board")
    mapped_counts = count(mapped)
    over = sum(n for k, n in mapped_counts.items() if k.startswith("SB_DFF")) > 7680
    if over:
        require(fmt == "gates" and not mapped_counts["SB_RAM40_4K"], "unexpected RAM expansion")
    else:
        memory_cells(mapped, False)
    require(not mapped_counts["SB_CARRY"], "unexpected carry chain")
    traces = dict(mapped=replay(work, model, "mapped", mapped_counts))

    launcher = []
    if share != Path("/usr/share"):
        launcher = ["bwrap", "--ro-bind", "/", "/", "--bind", work, work,
                    "--ro-bind", share, "/usr/share"]
    run(work, *launcher, "nextpnr-ice40", "--hx8k", "--package", "ct256", "--pcf", "board.pcf",
        "--json", "mapped.json", "--seed", "41", "--placer", "heap", "--router", "router1",
        "--freq", "25", "--report", "timing.json", "--write", "routed.json", "--asc", "pins.asc",
        log="route.log", expect_error=over)
    if over:
        log = (work / "route.log").read_text()
        used = int(re.search(r"ICESTORM_LC:\s+(\d+)/\s+7680", log)[1])
        reason = "no BELs remaining to implement cell type 'ICESTORM_LC'"
        require(used > 7680 and reason in log and not (work / "pins.asc").exists(),
                "unexpected placement failure")
        return dict(layout=dict(mapped=mapped_counts, placement="rejected", error=reason,
                                required_lc=used, available_lc=7680), traces=traces)
    clock, = json.loads((work / "timing.json").read_bytes())["fmax"].values()
    require(clock["constraint"] == 25 and clock["achieved"] >= 25, "clock setup estimate")
    routed = cells(work / "routed.json", "top")
    sites = memory_cells(routed, True)
    routed_counts = count(routed)
    require(routed_counts["SB_IO"] == 96 and
            set(routed_counts) == {"SB_IO", "SB_GB", "ICESTORM_LC", "ICESTORM_RAM"},
            "unexpected routed primitives")
    run(work, "yosys", "-qp", "read_json routed.json; rename top Board; write_verilog -noattr routed.v")
    traces["routed"] = replay(work, model, "routed", dict(routed_counts, SB_RAM40_4K=2))

    asc, traces["nominal"] = decode(work, model, "nominal", (work / "pins.asc").read_text(), sites, False)
    broken, traces["bad"] = decode(work, model, "bad", flip(asc, sites, False), sites, False)
    restored, traces["restored"] = decode(work, model, "restored", flip(broken, sites, True), sites, False)
    require(asc == restored and (work / "nominal.bin").read_bytes() ==
            (work / "restored.bin").read_bytes() != (work / "bad.bin").read_bytes(),
            "bitstream recovery")
    return dict(layout=dict(clock=clock, mapped=mapped_counts, routed=routed_counts, sites=sites),
                traces=traces)


def report(work, carry, baseline, verified, formats):
    fields = ("compiler", "target", "seed", "tools", "sources", "model", "database", "coverage")
    for field in fields:
        require(carry[field] == baseline[field], "carry control changed "+field)
    require(carry["layout"]["floating_carry"] == ["X11/Y15/lc4"] and
            not carry["traces"]["routed"]["accepted"], "carry control")
    netmap = json.loads((work / "v/netmap.json").read_bytes())
    signal = netmap["definitions"]["Core32"]["signals"]["phase"]
    require(signal["msb"] == 2 and signal["lsb"] == 0, "different CPU state width")
    data = {k: baseline[k] for k in fields}
    data["carry_control"] = dict(layout=carry["layout"], traces=carry["traces"])
    data["netmap"] = verified
    data["phase_source"] = signal["source"]
    data["formats"] = formats
    require(formats.keys() == INPUTS.keys(), "missing format")
    for fmt, result in formats.items():
        require(all(value == baseline["traces"][name] for name, value in result["traces"].items())
                and result["generic"]["raw"] == baseline["traces"]["board"], "changed observations")
        result["phase"] = phase(work / fmt)
    (work / "results.json").write_text(json.dumps(data, indent=2, sort_keys=True)+"\n")


def compare(work, compiler):
    carry = build(work / "carry", compiler, True, revision=REVISION)
    baseline = build(work / "v", compiler, False, revision=REVISION)
    verified = export(work, compiler)
    formats = {}
    share = Path(os.environ.get("XUMI_ICE_ROOT", "/usr")).resolve() / "share"
    for fmt, (name, reader) in INPUTS.items():
        path = work / fmt
        gates = generic(path, fmt)
        if fmt == "v":
            result = dict(layout=baseline["layout"], traces=baseline["traces"])
        else:
            # Synthesize the actual export, not the Verilog simulation copy.
            run(path, "yosys", "-qp", f"{reader} {name}; synth_ice40 -top Board -device hx -nocarry "
                "-json mapped.json; check -assert; write_verilog -noattr mapped.v", log="synth.log")
            result = place(path, fmt, share)
        result["generic"] = gates
        formats[fmt] = result
        print(fmt, gates["registers"], gates["logic"], result["layout"], flush=True)
    report(work, carry, baseline, verified, formats)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--work", type=Path, required=True)
    args = parser.parse_args()
    out = args.work.resolve()
    exe = args.compiler.resolve(strict=True)
    out.mkdir(parents=True)
    compare(out, exe)
