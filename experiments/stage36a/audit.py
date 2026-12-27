"""Independent invariants for the selected HX1K 256 x 16 layout."""

from collections import Counter
import json
import re

from .oracle import image, require


def expected_init(flip):
    # Each row uses logical data lanes 0,8,4,12,... in physical bit order.
    # See the 16-bit case of Yosys ice40/brams_map.v.
    rows = []
    for logical in image(flip):
        order = (0, 8, 4, 12, 2, 10, 6, 14, 1, 9, 5, 13, 3, 11, 7, 15)
        rows.append(sum(((logical >> bit) & 1) << lane for lane, bit in enumerate(order)))
    return {f"INIT_{i:X}": sum(rows[16*i+j] << (16*j) for j in range(16)) for i in range(16)}


def memory(cells, kind, flip):
    selected = [c for c in cells.values() if c["type"] == kind]
    require(len(selected) == 1, f"expected one {kind}")
    ram = selected[0]
    params = ram["parameters"]
    init = expected_init(flip)
    modes = {"READ_MODE", "WRITE_MODE"}
    if kind == "ICESTORM_RAM":
        modes.update(("NEG_CLK_R", "NEG_CLK_W"))
    require(set(params) == init.keys() | modes and all(int(params[k], 2) == 0 for k in modes),
            f"{kind} mode or parameter mismatch")
    for key, value in init.items():
        require(params[key] == f"{value:0256b}", f"{kind} initial data mismatch in {key}")
    return ram


def decoded(source, asc, flip):
    """Require exactly one active block. Other unused tiles can have zero data."""
    tiles = re.findall(r"^// RAM TILE (\d+) (\d+)$", source, re.M)
    require(len(tiles) == 1 and source.count("SB_RAM40_4K") == 1, "wrong active tiles")
    x, y = tiles[0]
    require(f") ram40_{x}_{y} (" in source and "SB_RAM40_4K #(" in source,
            "different decoded RAM instance")
    for port in ("R", "W"):
        require(f".{port}CLK(pin_21)" in source, "wrong clock pin")
    for mode in ("READ_MODE", "WRITE_MODE"):
        require(f".{mode}(0)" in source, "wrong mode")
    fields = re.findall(r"\.(INIT_[0-9A-F])\(256'h([0-9a-f]{64})\)", source)
    init = expected_init(flip)
    require(len(fields) == 16 and {key: int(val, 16) for key, val in fields} == init,
            "decoded initial data mismatch")
    marker = f".ram_data {x} {y}\n"
    require(asc.count(marker) == 1, "missing or duplicate tile data")
    physical = asc.split(marker)[1].splitlines()[:16]
    require(physical == [f"{v:064x}" for v in init.values()], "unpacked initial data mismatch")
    return f"X{x}/Y{y}/ram"


def implementation(work, mapped, chip, site, flip):
    layout = json.loads((work/"routed.json").read_bytes())["modules"]["top"]
    settings = layout["settings"]
    require([settings[k] for k in ("arch.type", "arch.package", "placer", "router")] ==
            ["hx1k", "tq144", "heap", "router1"] and int(settings["route"], 2)
            and int(settings["place"], 2), "unexpected placement or routing")
    cells = layout["cells"]
    counts = dict(Counter(c["type"] for c in cells.values()))
    require(set(counts) == {"ICESTORM_RAM", "ICESTORM_LC", "SB_GB", "SB_IO"},
            "unexpected physical primitives")
    ramb = memory(cells, "ICESTORM_RAM", flip)
    mapped_ram = memory(mapped["cells"], "SB_RAM40_4K", flip)
    require(ramb["attributes"]["NEXTPNR_BEL"] == site, "wrong RAM site")
    clock = "clk$SB_IO_IN_$glb_clk"
    for port in ("RCLK", "WCLK"):
        require(mapped_ram["connections"][port] == mapped["ports"]["clk"]["bits"] and
                ramb["connections"][port] == layout["netnames"][clock]["bits"], "wrong RAM clock")
    io = {name.removesuffix("$sb_io"): c["attributes"]["NEXTPNR_BEL"]
          for name, c in cells.items() if c["type"] == "SB_IO"}
    constrained = dict(re.findall(r"constrained '([^']+)' to bel '([^']+)'",
                                  (work/"route.log").read_text()))
    pcf = dict(re.findall(r"^set_io (\S+) (\d+)$", (work/"pins.pcf").read_text(), re.M))
    pins = re.findall(r"\b(input|output) pin_(\d+)", chip)
    require(len(io) == len(pins) == len(set(pcf.values())) == 68 and io == constrained and
            io.keys() == pcf.keys() and {pin: "output" if name.startswith("q[") else "input"
                                         for name, pin in pcf.items()} == {p: d for d, p in pins},
            "wrong physical ports")
    fmax = json.loads((work/"timing.json").read_bytes())["fmax"]
    require(set(fmax) == {clock} and fmax[clock]["achieved"] >= fmax[clock]["constraint"] == 25,
            "clock target not met")
    return dict(site=site, routed=counts, fmax_MHz=fmax[clock], init_bits=16*256)


def elaborated(path):
    types = Counter(re.findall(r'\.scope module, "[^"]+" "([^"]+)"', path.read_text()))
    for name in ("tb", "Chip", "Ram"):
        types.pop(name, None)
    return dict(types)


def image_difference(root):
    """A one-bit logical fault must cause exactly its expected INIT delta after unpacking."""
    clean = expected_init(False)["INIT_A"]
    changed = expected_init(True)["INIT_A"]
    require(clean ^ changed == 1 << 221, "unexpected physical bit index")
    for file in ("decoded.asc", "chip.v"):
        before, after = ((root/k/file).read_text() for k in ("old", "flip"))
        require(before.count(f"{clean:064x}") == 1 and
                before.replace(f"{clean:064x}", f"{changed:064x}") == after,
                f"changes outside INIT_A in {file}")
    return dict(field="INIT_A", bit=221)
