"""Independent reference: image bytes, public IceStorm data, pins and interface only."""
from collections import defaultdict
from functools import lru_cache
import os
from pathlib import Path
import re
import shutil
import subprocess

from experiments.evidence_output import new_report, save_report

ROOT = Path(os.environ.get("XUMI_ICE_ROOT", "/usr"))
MODEL = ROOT / "share/yosys/ice40/cells_sim.v"
CHIPDB = ROOT / "share/fpga-icestorm/chipdb"


def require(condition, detail):
    if not condition:
        raise ValueError(detail)


def command(work, program, *args, fail=False):
    # Acquisition of the independent tools is a host concern, never part of
    # the isolated xumi invocation. Keep decoder messages even after failure.
    cmd = [ROOT / "bin" / program, *args]
    result = subprocess.run(cmd, cwd=work, capture_output=True, text=True, timeout=100,
                            env={**os.environ, "PYTHONHASHSEED": "0"})
    with (work / "reference.log").open("a") as log:
        print([str(arg) for arg in cmd], result.returncode, result.stderr, file=log)
    require(result.returncode == (1 if fail else 0), (cmd, result.returncode, result.stderr[-1500:],
                                                      result.stdout[-512:]))
    return result.stdout


@lru_cache(maxsize=3)
def pad_tables(part, package):
    # IceStorm package, enable and global pad maps precede its routing graph.
    with (CHIPDB / f"chipdb-{part[-2:]}.txt").open() as db:
        tables = []
        for line in db:
            if line.startswith(".net "):
                break
            tables.append(line)
    header = "".join(tables)

    def records(key):
        return [line.split() for line in header.split(f"\n.{key}\n", 1)[1].split("\n\n", 1)[0].splitlines()]

    pads = {pin: (x, y, lane) for pin, x, y, lane in records("pins " + package)}
    enables = {(x, y, i): (u, v, j) for x, y, i, u, v, j in records("ieren")}
    bits = {key: (int(row), int(col)) for key, row, col in
            re.findall(r"^(IOB_\d\.PINTYPE_\d|IoCtrl\.IE_\d) B(\d+)\[(\d+)\]$", header, re.M)}
    extra = {key: (bank, x, y) for key, bank, x, y in records("extra_bits")}
    globals_ = {extra["padin_glb_netwk." + number]: (x, y, i)
                for x, y, i, number in records("gbufpin")}
    return pads, enables, bits, globals_


def pad_modes(asc, part, package, expected):
    pads, enables, bits, globals_ = pad_tables(part, package)
    tiles = {(x, y): rows.splitlines() for x, y, rows in
             re.findall(r"^\.io_tile (\d+) (\d+)\n((?:[01]{18}\n){16})", asc, re.M)}

    def setting(x, y, field):
        row, col = bits[field]
        return int(tiles[x, y][row][col])

    for pin, direction in expected.items():
        x, y, z = pads[pin]
        u, v, lane = enables[x, y, z]
        mode = sum(setting(x, y, f"IOB_{z}.PINTYPE_{bit}") << bit for bit in range(6))
        ie = setting(u, v, f"IoCtrl.IE_{lane}") ^ (part == "hx1k")
        require(ie == (direction == "input") and mode == (1 if ie else 25),
                (pin, direction, f"input_enable={ie} mode={mode}"))
    slots = {pads[pin]: pin for pin, direction in expected.items() if direction == "input"}
    clocks = sorted(slots[globals_[key]] for key in
                    re.findall(r"^\.extra_bit (\d+) (\d+) (\d+)$", asc, re.M) if key in globals_)
    return clocks


def wrapper(verilog, top, pins, outputs):
    require(re.fullmatch(r"[a-zA-Z_]\w*", top), top)
    # Icarus rejects a separately declared reg at an ANSI output. Move
    # only the declaration, preserving the decoder's exact initial value.
    for pin in re.findall(r"^reg (pin_\w+) = 0;$", verilog, re.M):
        verilog, count = re.subn(rf"\boutput {pin}\b", f"output reg {pin}", verilog)
        require(count == 1, f"missing output {pin}")
        verilog = verilog.replace(f"reg {pin} = 0;", f"initial {pin} = 0;")
    bits = defaultdict(list)
    ports = []
    for label in pins:
        match = re.fullmatch(r"([a-zA-Z_]\w*)(?:\[(\d+)\])?", label)
        require(match, f"invalid pin name {label}")
        bits[match[1]].append(int(match[2]) if match[2] else None)
    require(outputs <= bits.keys(), ("unknown output", outputs - bits.keys()))
    for base, indices in bits.items():
        width = ""
        if indices != [None]:
            require(set(indices) == set(range(len(indices))), ("incomplete bus", base, indices))
            width = f"[{len(indices)-1}:0] "
        direction = "output" if base in outputs else "input"
        ports.append(f"{direction} {width}{base}")
    connections = ", ".join(f".pin_{pad}({name})" for name, pad in pins.items())
    return verilog + f"\nmodule {top}({', '.join(ports)});\nraw_pads pads({connections});\nendmodule\n"


def decode(work, image, part, package, pins, top, outputs, *, ram=False, dsp=False):
    """Emit chip.v for downstream pin replay; do not read the producer's graph."""
    require(work.is_dir() and not (work / "image.bit").exists(), work)
    shutil.copyfile(image, work / "image.bit")
    command(work, "iceunpack", "image.bit", "recovered.asc")
    asc = (work / "recovered.asc").read_text()
    require(re.findall(r"^\.device (\S+)$", asc, re.M) == [part[-2:]], "wrong device image")

    raw = command(work, "icebox_vlog", "-l", "-d", package, "-n", "raw_pads", "recovered.asc")
    save_report(new_report(work / "raw.v"), raw)
    declaration, = re.findall(r"^module raw_pads \(([^)]*)\);", raw, re.M)
    actual = {}
    for item in declaration.split(","):
        mode, pin = item.strip().split()
        require(pin.startswith("pin_") and pin[4:] not in actual, ("unknown or repeated pad", pin))
        actual[pin[4:]] = mode
    expected = {pad: "output" if name.split("[")[0] in outputs else "input" for name, pad in pins.items()}
    require(len(expected) == len(pins) and actual == expected,
            ("different pinout", actual.items() ^ expected.items()))
    clocks = pad_modes(asc, part, package, expected)

    def sites(role):
        return sorted([int(x), int(y), int(slot)] for x, y, slot in
                      re.findall(rf"/\* {role}\s+(\d+)\s+(\d+)\s+(\d+) \*/", raw))
    luts = sites("LUT")
    flops = [[int(x), int(y), int(slot)] for x, y, slot, pin in
             re.findall(r"/\* FF\s+(\d+)\s+(\d+)\s+(\d+) \*/ always @\(posedge pin_(\w+)\)", raw)
             if pin in clocks]
    require(len(flops) == len(re.findall(r"/\* FF .*?\*/ always", raw)), "unexpected FF clock")
    require(not sites("CARRY"), "unmodeled carry")
    ram_tiles = re.findall(r"^// RAM TILE (\d+) (\d+)$", raw, re.M)
    require(len(ram_tiles) == int(ram) == raw.count("SB_RAM40_4K"), ("RAM count", ram_tiles))
    ram_site = memory = None
    if ram:
        x, y = ram_tiles[0]
        ram_site = f"X{x}Y{y}/ram"
        from .ram import restore as restore_ram
        raw, memory = restore_ram(asc, raw, part, int(x), int(y), pins["clk"], mask=not dsp)
    mac = None
    if dsp:
        from .dsp import restore
        raw, mac = restore(work / "recovered.asc", raw, CHIPDB / "chipdb-5k.txt")
    source = wrapper(raw, top, pins, outputs)
    save_report(new_report(work / "chip.v"), source)
    shutil.copyfile(MODEL, work / "cells_sim.v")
    # Unlike icebox_vlog -D, Yosys also checks global clock inputs and hard
    # macro outputs. It sees only decoded Verilog and the public model.
    command(work, "yosys", "-qp", "read_verilog -lib -DNO_ICE40_DEFAULT_ASSIGNMENTS cells_sim.v; "
            "read_verilog chip.v; hierarchy -check -top " + top + "; proc; check -assert; scc -expect 0")
    return dict(lut=luts, dff=sorted(flops), ram=ram_site, dsp=mac["site"] if mac else None,
                memory=memory, multiplier=mac, pads=actual, clock_pads=clocks, independent_routing=True,
                pin_mode_checked=True, drivers_checked=True, behavior="not_run")
