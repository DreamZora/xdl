"""Handoff/retry firmware on four DmaSoc exports, before and after synthesis."""

import argparse
from concurrent.futures import ProcessPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
from struct import pack_into
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from ...r6c import firmware
from ...r6c.hardware.structure import flattened, same, size
from ...stage7a.runner import check_hierarchy, check_ports
from ...stage7d.measure import digest, version
from ...stage8a.system_netlist import RTL, TARGETS
from ...stage8b.system_hw.bench import replay
from ...stage8b.system_hw.report import emit
from ...stage8b.system_hw.structure import array, gate_rom, gate_words
from ...syntax.verify_rtl import run, yosys_read
from .. import DEVICE, HOST, generate
from ..system import prepare

TOP = "DmaSoc"
PROFILE = "retry"


def inputs(work, case):
    if ((case.samples, len(case.rows), len(case.ports.outputs), sum(case.ports.outputs.values()))
            != (4614, 4870, 159, 1598) or any(row[0]["scan"] for row in case.rows[:case.samples])):
        raise ValueError("changed execution, port width or scan")
    rom, ram = bytearray(), bytearray()
    for i, (pins, post, pre) in enumerate(case.rows[case.samples:]):
        if (pins["rst"], pins["scan"], pins["scan_addr"]) != (1, 1, i):
            raise ValueError(f"bad scan at word {i}")
        for pin, block in (("probe_rom", rom), ("probe_ram", ram)):
            if pre[pin] != post[pin]:
                raise ValueError(f"{pin} changed during scan at {i}")
            block.extend(post[pin].to_bytes(4, "little"))
    expected = bytearray(generate.data())
    src, dst = firmware.SRC - firmware.DATA, firmware.DST - firmware.DATA
    if expected[src:src+4] != bytes.fromhex("efbeadde"):
        raise ValueError("expected old source")
    pack_into("<I", expected, src, 0xc0804000)
    expected[dst:dst+253] = expected[src:src+253]
    pack_into("<4I", expected, len(expected)-16, 2, 1, 0, 1)
    if ram != expected or rom != generate.image(PROFILE):
        raise ValueError("ROM, copied bytes, guard, source or completion mismatch")
    return dict(rom=sha256(rom).hexdigest(), final_ram=sha256(ram).hexdigest(),
                firmware_cycles=case.samples, scan_cycles=256, vectors=digest(work/"vectors.jsonl"),
                project=digest(work/"project.json"), outputs=159, output_bits=1598)


def inventory(modules, case, target):
    check_hierarchy(modules, case.graph, netlist=True)
    top = modules[TOP]
    check_ports(top, case.ports.inputs, case.ports.outputs)
    pins = {name: body["bits"] for name, body in top["ports"].items()}
    cpu, cache, bridge = (top["cells"][u]["connections"] for u in ("cpu", "cache", "bridge"))
    names = {"req_data": "wdata", "rsp_data": "rdata"}
    for port in HOST | DEVICE:
        same(cpu, names.get(port, port), cache, port)
        same(cache, "m_"+port, bridge, port)
        same(cache, port, pins, "local_"+port)
        same(bridge, port, pins, "lower_"+port)
    for pin, value in (("size_code", ["0", "1"]), ("strb", ["1"]*4)):
        if bridge[pin] != value:
            raise ValueError(f"wrong bridge {pin}")
        same(cpu, pin, pins, "local_"+pin)
        same(bridge, pin, pins, "lower_"+pin)
    for pin in ("clk", "rst"):
        same(cache, pin, pins, pin)
    for pin in ("i_on", "d_on", "cache_dma"):
        if cache[pin] != ["1"]:
            raise ValueError(f"disabled cache option {pin}")
    if target == "gates":
        boot = gate_rom(modules["BootRom"], generate.image(PROFILE))
        shared = gate_words(modules["SharedRam"], generate.data())
    else:
        boot = array(modules["BootRom"], "BootRom", generate.image(PROFILE), 0)
        shared = array(modules["SharedRam"], "SharedRam", generate.data(), 1)
    return dict(**size(case.graph), boot=boot, shared=shared)


def verify(compiler, target):
    with TemporaryDirectory(prefix="r7-soc-") as tmp:
        work = Path(tmp)
        case = prepare(work, "handoff", PROFILE)
        stimulus = inputs(work, case)
        source, stats = emit(work, compiler, case, target)
        original = work / (f"input.{target}" if target in RTL else "input.il")
        original.write_bytes(source)
        run(work, compiler, *case.args, "--emit", "netmap", "-o", "netmap.json", timeout=120)
        run(work, compiler, *case.args, "--verify-map", "netmap.json",
            "--verify-"+target, original.name, timeout=120)
        stimulus["netmap"] = digest(work/"netmap.json")
        read = yosys_read(target, "input") if target in RTL else "read_rtlil input.il"
        inspect = "proc; memory_share; memory_collect" if target in RTL else "write_verilog -noattr raw.v"
        script = (f"{read}; hierarchy -check -top {TOP}; design -save orig; {inspect}; "
                  "check -assert; write_json raw.json; design -load orig; "
                  f"synth -top {TOP} -flatten -noabc; check -assert; scc -expect 0; "
                  "select -assert-none t:$mem*; write_json mapped.json; write_verilog -noattr netlist.v")
        start = perf_counter_ns()
        run(work, "/usr/bin/time", "-f", "%M", "-o", "rss", "yosys", "-q", "-p", script, timeout=300)
        cost = dict(export=stats, yosys_ns=perf_counter_ns()-start, yosys_peak_kib=int((work/"rss").read_text()))
        raw = inventory(json.loads((work/"raw.json").read_bytes())["modules"], case, target)
        result = flattened(json.loads((work/"mapped.json").read_bytes())["modules"], case.ports)
        cost["original_ns"] = replay(original if target in RTL else work/"raw.v", case)
        cost["mapped_ns"] = replay(work/"netlist.v", case)
        print(target, "raw + mapped PASS", result["mapped"], "depth", result["logic"]["depth"], flush=True)
        return stimulus, dict(**result, raw=raw, cost=cost)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    cli.add_argument("--jobs", type=int, default=1)
    cli.add_argument("--json", type=Path)
    args = cli.parse_args()
    compiler = args.compiler.resolve(strict=True)
    if args.jobs < 1 or args.json and args.json.resolve() == compiler:
        cli.error("expected positive job count and a separate output file")
    tools = dict(compiler=digest(compiler), version=version(compiler, "--version"),
                 yosys=version("yosys", "-V"), iverilog=version("iverilog", "-V"), vvp=version("vvp", "-V"))
    report = dict(tools=tools, mode="handoff", profile=PROFILE, targets={})
    with ProcessPoolExecutor(max_workers=args.jobs) as pool:
        tasks = {key: pool.submit(verify, compiler, key) for key in TARGETS}
        for key, job in tasks.items():
            stimulus, result = job.result()
            if report.setdefault("inputs", stimulus) != stimulus:
                raise ValueError("changed stimulus or mapping between exports")
            report["targets"][key] = result
    if digest(compiler) != tools["compiler"]:
        raise ValueError("compiler changed during verification")
    if args.json:
        args.json.write_text(json.dumps(report, sort_keys=True, indent=2)+"\n")


if __name__ == "__main__":
    main()
