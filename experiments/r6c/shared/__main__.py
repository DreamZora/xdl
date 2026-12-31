"""Check the shared RAM in the interpreter, four emitted designs and their synthesized netlists."""
import argparse
from functools import cache
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from ...axi_lite.replay import simulation
from ...baselines.runner import check_fault
from ...example_history import ROOT
from ...stage5.runner import edit
from ...stage6a.oracle import vectors_text
from ...stage7a.runner import check_ports, invoke, success
from ...stage7d.measure import digest, version
from ...stage8a.small import ALLOWED
from ...stage8b.hardware.audit import mapped
from ...stage8b.hardware.runner import TARGETS
from ...stage8b.system import image_text
from ...stage8b.system_hw.bench import replay
from ...stage8b.system_hw.structure import array, gate_words
from ...syntax.verify_rtl import run, yosys_read
from . import INPUTS, OUTPUTS, DEBUG
from .oracle import IMAGE, rows

SOURCE = ROOT / "examples/dma/SharedRam.xdl"
PORTS = SimpleNamespace(inputs=dict(clk=1, **INPUTS), outputs=OUTPUTS, name="SharedRam")


def isolation(module):
    """Trace all mapped AXI outputs back to input ports or a state boundary."""
    drivers = {}
    for cell in module["cells"].values():
        if "DFF" in cell["type"]:
            continue
        pins = cell["connections"]
        drivers[pins["Y"][0]] = [b for pin, bits in pins.items() if pin != "Y" for b in bits]

    def bits(names):
        return [b for p in names if p.startswith(("c_", "d_")) for b in module["ports"][p]["bits"]]

    sources = set(bits(INPUTS))
    outputs = bits(OUTPUTS.keys() - DEBUG.keys())
    qualifiers = bits(DEBUG)

    @cache
    def reached(bit):
        return bit in sources or any(reached(src) for src in drivers.get(bit, ()))

    if any(reached(b) for b in outputs + qualifiers):
        raise ValueError("AXI combinational input-to-output path")
    return dict(input_bits=len(sources), output_bits=len(outputs), request_bits=len(qualifiers), paths=0)


def hardware(work, case, cmd, target):
    code = success(invoke(work, cmd, "--emit", target, timeout=150))
    rtl = target in ("sv", "v")
    path = work / (f"input.{target}" if rtl else "input.il")
    path.write_text(code)
    read = yosys_read(target, "input") if rtl else "read_rtlil input.il"
    inspect = "proc; memory_share; memory_collect" if rtl else "write_verilog -noattr raw.v"
    run(work, "yosys", "-q", "-p",
        f"{read}; hierarchy -check -top SharedRam; design -save src; {inspect}; "
        "check -assert; write_json raw.json; design -load src; "
        "synth -top SharedRam -flatten -noabc; check -assert; scc -expect 0; "
        "select -assert-none t:$mem*; write_json mapped.json; write_verilog -noattr netlist.v",
        timeout=300)

    def module(name):
        modules = json.loads((work / f"{name}.json").read_bytes())["modules"]
        if set(modules) != {"SharedRam"}:
            raise ValueError("unexpected module inventory")
        unit = modules["SharedRam"]
        check_ports(unit, PORTS.inputs, PORTS.outputs)
        if unit.get("memories"):
            raise ValueError("uncollected memory")
        return unit

    raw = module("raw")
    cells = raw["cells"].values()
    if not rtl:
        extra = "$mem_v2" if target == "rtlil" else "$_DFFE_PP_"
        if {c["type"] for c in cells} - ALLOWED[target] - {extra}:
            raise ValueError("unexpected direct cell")
    if target == "gates":
        if any(len(b) != 1 for c in cells for b in c["connections"].values()):
            raise ValueError("wide pin on a gate")
        ram = gate_words(raw, IMAGE)
    else:
        ram = array(raw, "SharedRam", IMAGE, 1)
    flat = module("mapped")
    cost = mapped(flat)
    graph = isolation(flat)
    if cost["flops"] < len(IMAGE)*8:
        raise ValueError("lost data bits")
    replay(path if rtl else work / "raw.v", case)
    replay(work / "netlist.v", case)
    return dict(sha256=digest(path), raw=ram, mapped=cost, isolation=graph)


def coverage(trace):
    active = [(p, b) for p, _, b in trace if not p["rst"]]
    events = [b for _, b in active if b["grant"]]
    holds = {key: sum(b[key+"valid"] and not p[key+"ready"] for p, b in active)
             for key in ("c_b", "c_r", "d_b", "d_r")}
    return dict(samples=len(trace), grants=len(events), writes=sum(b["wr_fire"] for b in events),
                reads=sum(b["rd_fire"] for b in events), refused=sum(b["grant_error"] for b in events),
                dma=sum(b["grant_dma"] for b in events), stalled=holds,
                competition=sum(b["c_req"] and b["d_req"] for b in events),
                scan=sum(p["scan"] for p, _, _ in trace))


FAULTS = {
    "cpu_priority": ("dma & (!cpu | prefer_dma)", "dma & !cpu", 3, "grant_dma", 1, 0),
    "last_inverted": ("dma_r & dma_end", "dma_r & !dma_end", 4, "d_rlast", 1, 0),
    "wait_for_bready": ("drive c_bvalid = cpu_b", "drive c_bvalid = cpu_b & c_bready",
                        5, "c_bvalid", 1, 0),
    "lose_low_byte": ("bit_at(mask, 0) ? 255 : zero", "zero", 12, "rd_data", 0xde34be78, 0xde34be13),
    "ignore_inject": ("bad_write | fail_b", "bad_write", 179, "d_bresp", 2, 0),
    "repeat_inject": ("next injected = injected | fail_b", "next injected = 0", 182, "d_bresp", 0, 2),
}


def mutations(work, cmd, case):
    path = work / SOURCE.name
    original = path.read_text()
    report = {}
    try:
        for name, (old, new, n, pin, want, got) in FAULTS.items():
            path.write_text(edit(original, old, new))
            proc = invoke(work, cmd, "--sim", "vectors.jsonl")
            diff = n, "after", pin, want, got
            diagnostic = check_fault(proc, cmd, case, diff)
            report[name] = dict(line=original[:original.index(old)].count("\n")+1,
                                first_difference=diff, diagnostic=diagnostic)
    finally:
        path.write_text(original)
    return report


def check(compiler, orc, quick):
    trace = list(rows())
    case = SimpleNamespace(vectors=trace, rows=trace, ports=PORTS)
    with TemporaryDirectory(prefix="xumi-r6c-ram-") as tmp:
        work = Path(tmp)
        (work / SOURCE.name).write_bytes(SOURCE.read_bytes())
        (work / "data.hex").write_text(image_text(IMAGE))
        vec = work / "vectors.jsonl"
        vec.write_text(vectors_text(case))
        cmd = [compiler, SOURCE.name, "--image", "DATA=data.hex"]
        simulation(work, cmd, "interpreter", trace)
        report = dict(source_sha256=digest(work / SOURCE.name), image_sha256=sha256(IMAGE).hexdigest(),
                      vectors_sha256=digest(vec), tools=dict(xumi=version(compiler, "--version")),
                      coverage=coverage(trace), orc="unchecked", hardware={})
        if orc:
            result = invoke(work, [orc, *cmd[1:]], "--sim", vec.name, "--engine", "orc")
            message = "E_TARGET: LLVM ORC does not support memory cells"
            if result.returncode != 1 or result.stdout or message not in result.stderr:
                raise ValueError(f"expected {message}, got {result.stderr[:200]}")
            report["orc"] = "E_TARGET"
        report["faults"] = mutations(work, cmd, case)
        if not quick:
            report["tools"].update(yosys=version("yosys", "-V"), iverilog=version("iverilog", "-V"),
                                   vvp=version("vvp", "-V"))
            for target in TARGETS:
                outcome = hardware(work, case, cmd, target)
                report["hardware"][target] = outcome
                print(target, outcome["mapped"], flush=True)
        return report


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    cli.add_argument("--orc", type=Path)
    cli.add_argument("--quick", action="store_true", help="skip synthesis and hardware")
    cli.add_argument("--json", type=Path)
    args = cli.parse_args()
    result = check(args.compiler.resolve(strict=True), args.orc and args.orc.resolve(strict=True), args.quick)
    if args.json:
        args.json.write_text(json.dumps(result, indent=2, sort_keys=True)+"\n")
    print("SharedRam", result["coverage"], "ORC", result["orc"])


if __name__ == "__main__":
    main()
