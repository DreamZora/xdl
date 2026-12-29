"""Validate the exact RAM contents at every boundary and check every external pin."""
from collections import Counter
from hashlib import sha256
import json
import re

from .oracle import HERE, OUTPUTS, memory, require, trace


# Test harness wiring is frozen independently of nextpnr's PCF. Grouping each
# direction as a vector lets icebox_vlog emit directly compilable Verilog.
INPUT = "J3 A1 B7 B9 B11 B13 B15 C1 C3 C5".split()
OUTPUT = """A5 A7 A10 A15 B1 B3 B5 C7 C9 C11 C13 C16 D2 D4 D6 D8 D10 D13 D15 E2 E4 E6
E10 E13 E16 F2 F4 F7 F11 F13 F15 G1 G3 G5 G11 G13 G15 H1 H3 H5 H11 H13 H16 J2 J5 J11
J13 J15 K1 K4 K9 K12 K14 K16 L3 L5 L7 L10 L12 L14 M1 M3 M5 M7 M9 M12 M14 M16 N3 N5 N7
N10 N16 P2 P5 P7 P9 P11 P13 P15 R1 R3 R5 R9 R11 R14""".split()
MODEL = "b5b2bcd86c0d6eea269015aaebff1d5fb66e7ec3f7eded0bde07406e5ac99527"
DATABASE = "9d6b5b39de8cfade7c7826fdfadb58bc223a85b97c2ab699b5d2cf6dda013f10"


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def socket():
    require(len(set(INPUT + OUTPUT)) == 96 and len(INPUT) == 10
            and len(OUTPUT) == sum(OUTPUTS.values()), "wrong pin count")
    names = dict(clk=1, rst=1, switches=8, **OUTPUTS)
    nets = [k if width == 1 else f"{k}[{i}]" for k, width in names.items() for i in range(width)]
    expected = sorted(f"set_io {k} {p}" for k, p in zip(nets, INPUT + OUTPUT, strict=True))
    require(sorted((HERE / "board.pcf").read_text().splitlines()) == expected, "wrong board pins")
    return "".join(f"set_io {key}[{i}] {p}\n" for key, pins in (("pins_in", INPUT),
                   ("pins_out", OUTPUT)) for i, p in enumerate(pins))


def image(half, bad=False):
    # Yosys ice40/brams_map.v distributes 16 logical bits by bit-reversed lane.
    words = [sum(((word >> (16*half + lane)) & 1) << int(f"{lane:04b}"[::-1], 2)
                 for lane in range(16)) for word in memory(bad)]
    return [f"{sum(words[i+j] << (16*j) for j in range(16)):064x}" for i in range(0, 256, 16)]


def memory_cells(cells, routed):
    kind = "ICESTORM_RAM" if routed else "SB_RAM40_4K"
    selected = [v for v in cells.values() if v["type"] == kind]
    require(len(selected) == 2, "expected two RAMs")
    locations = {}
    for cell in selected:
        p = cell["parameters"]
        require(all(p[k] == "00" for k in ("READ_MODE", "WRITE_MODE")), "wrong 256x16 mode")
        lines = [f"{int(p[f'INIT_{i:X}'], 2):064x}" for i in range(16)]
        half = [image(0), image(1)].index(lines)
        require(half not in locations, "duplicate halfword")
        if routed:
            require(p["NEG_CLK_R"] == p["NEG_CLK_W"] == "0", "wrong RAM clock polarity")
            site = re.fullmatch(r"X(\d+)/Y(\d+)/ram", cell["attributes"]["NEXTPNR_BEL"])
            require(site, "missing RAM location")
            locations[half] = " ".join(site.groups())
        else:
            locations[half] = None
    return [locations[i] for i in range(2)]


def inspect_asc(text, sites, bad=False):
    lines = text.splitlines()
    for half, site in enumerate(sites):
        marker = ".ram_data " + site
        require(lines.count(marker) == 1, marker)
        first = lines.index(marker) + 1
        require(lines[first:first+16] == image(half, bad), f"RAM contents at {site}")


def flip(text, sites, bad):
    inspect_asc(text, sites, bad)
    lines = text.splitlines(keepends=True)
    index = lines.index(f".ram_data {sites[0]}\n") + 1 + 14
    # The last bit of INIT_E is logical bit 0 at byte address 0x80000380.
    lines[index] = f"{int(lines[index], 16) ^ 1:064x}\n"
    result = "".join(lines)
    inspect_asc(result, sites, not bad)
    return result


def validate(text, bad=False):
    expected = trace(bad)
    lines = text.splitlines()
    require(lines and lines[-1] == "END 312" and len(lines) == len(expected)+1, "truncated trace")
    for line, (cycle, phase, pins) in zip(lines[:-1], expected, strict=True):
        values = line.split()
        require(values[:2] == [str(cycle), phase], "wrong phase")
        for (name, want), raw in zip(pins.items(), values[2:], strict=True):
            require(re.fullmatch("[a-f0-9]+", raw) and int(raw, 16) == want,
                    f"{cycle} {phase} {name} expected {want:x} got {raw}")
    return sha256(text.encode()).hexdigest()


def coverage():
    rows = [pins for _, phase, pins in trace() if phase == "S"]
    first = next(((cycle, phase, a["payload"], b["payload"])
                  for (cycle, phase, a), (_, _, b) in zip(trace(), trace(True), strict=True) if a != b))
    require(first == (37, "S", 0x609ba7d4, 0x609ba7d5), "wrong first mismatch")
    return dict(cycles=len(rows), observations=len(trace()), first_difference=list(first),
                counts={k: sum(r[k] for r in rows) for k in
                        ("request", "response", "instruction", "retire", "store", "enable_io")},
                write_lanes=dict(Counter(str(r["lanes"]) for r in rows if r["store"])),
                stopped=[rows[155]["leds"], rows[-1]["leds"]])


def cells(path, top):
    return json.loads(path.read_bytes())["modules"][top]["cells"]
