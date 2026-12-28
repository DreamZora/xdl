"""Verify decoded placements and replay the frozen calendar through TQ144 pins."""
import json
import re
import shutil

from ..stage33b.audit import declarations, sites
from ..stage82capture.check import compare_pins
from ..stage82capture.reference import INPUTS, replay
from ..stage82capture.__main__ import first
from . import PCF, digest, run, require


def bench(out, pins, swap):
    original = (out.parent/"tb.v").read_text()
    pins = dict(pins)
    if swap:
        a, b = "amplitude[0]", "amplitude[1]"
        pins[a], pins[b] = pins[b], pins[a]
    bindings = ", ".join(f".pin_{pin}({port})" for port, pin in pins.items())
    return re.sub(r"^Capture dut\(.*\);$", f"Chip dut({bindings});", original, flags=re.M)


def oracle(path, mode):
    rows = [json.loads(line)["inputs"] for line in (path/(mode+".jsonl")).read_text().splitlines()]
    for row in rows:
        x = row["amplitude"]
        row["amplitude"] = (x & ~3) | (x & 1) << 1 | (x & 2) >> 1
    return replay(rows, mode=="modified")[0]


def execute(out, mode, expected):
    run(out, "icepack", "design.asc", "chip.bin")
    run(out, "iceunpack", "chip.bin", "unpacked.asc")
    run(out, "icepack", "unpacked.asc", "copy.bin")
    require((out/"chip.bin").stat().st_size == 32220 and digest(out/"chip.bin") == digest(out/"copy.bin"),
            "failed bitstream round trip")
    source = run(out, "icebox_vlog", "-d", "tq144", "-l", "-n", "Chip", "unpacked.asc")
    (out/"chip.v").write_text(source)
    pins = dict(re.findall(r"^set_io (\S+) (\d+)$", PCF.read_text(), re.M))
    ports = re.findall(r"\b(input|output|inout) pin_(\d+)", source)
    require(len(ports)==48 and {pin: direction for direction,pin in ports} ==
            {pin: "input" if k.split("[")[0] in INPUTS else "output" for k,pin in pins.items()}, "I/O mismatch")
    cells = json.loads((out/"routed.json").read_text())["modules"]["top"]["cells"]
    require(not any(int(v,2) for v in cells["$PACKER_GND"]["parameters"].values()), "unexpected ground")
    layout = sites(cells, source)
    (out/"compiled.v").write_text(declarations(source))
    run(out, "yosys", "-qp", "read_verilog compiled.v; hierarchy -check -top Chip; proc; check -assert; scc -expect 0")
    shutil.copyfile(out.parent/"pins.txt", out/"pins.txt")
    faulty = oracle(out.parent, mode)
    diff = first(expected, faulty)
    require(diff, "swap unobservable")
    for case in ("normal", "swapped", "restored"):
        swap = case == "swapped"
        (out/"tb.v").write_text(bench(out, pins, swap))
        run(out, "iverilog", "-g2005", "-s", "tb", "-o", "chip.vvp", "compiled.v", "tb.v")
        trace = run(out, "vvp", "chip.vvp")
        (out/(case+".txt")).write_text(trace)
        mismatch = compare_pins(expected, trace)
        require(mismatch == (diff if swap else None), (case, mismatch, diff))
        require(compare_pins(faulty if swap else expected, trace) is None, case)
    files = {k: digest(out/k) for k in ("chip.bin","unpacked.asc","chip.v","compiled.v",
                                         "normal.txt","swapped.txt","restored.txt")}
    return dict(files=files, sites=layout, fault=diff, events=len(expected))
