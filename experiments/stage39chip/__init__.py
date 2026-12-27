"""Independent package-level oracle for the registered read_new RTLIL experiment."""
from collections import Counter
from hashlib import sha256
from pathlib import Path
import re
import shutil

from ..stage36a import audit, oracle
from ..stage36a.oracle import require
from ..stage36c import SOCKET

HERE = Path(__file__).resolve().parent
CASES = ("mask", "whole")


def expected(case, flip=False):
    require(case in CASES, "unknown write policy")
    if case == "mask":
        yield from oracle.trace(new=True, flip=flip)
        return
    words = oracle.image(flip)
    q = None
    for step, (group, pins) in enumerate(oracle.transactions(), 1):
        if q is not None:
            yield step, "P", group, q
        if pins["rst"]:
            q = 0
        else:
            if pins["we"]:
                words[pins["waddr"]] = pins["wdata"]
            if pins["re"]:
                q = words[pins["raddr"]]
        yield step, "S", group, q


def compare(text, case, flip=False):
    """Check every sample. Also score against the opposite policy or the unflipped image."""
    reference = case if flip else ("whole" if case == "mask" else "mask")
    lines = iter(text.splitlines())
    first, differences = None, 0
    for row, other in zip(expected(case, flip), expected(reference), strict=True):
        step, phase, group, value = row
        actual = next(lines, "")
        require(row[:3] == other[:3] and actual == f"{step} {phase} {value:016b}",
                f"{group} {step} {phase} expected {value:016b}, got {actual!r}")
        if value != other[3]:
            differences += 1
            if first is None:
                first = dict(step=step, phase=phase, group=group, expected=other[3], actual=value)
    require(list(lines) == [f"END {step}"], "extra or missing sample")
    require(first and first["step"] == (175 if flip else 261) and first["phase"] == "S",
            "missing or misplaced first error")
    return dict(sha256=sha256(text.encode()).hexdigest(), cycles=step, observations=2*step-1,
                negative_control=dict(compared_to=reference, differences=differences, first=first))


def prepare(work, case):
    work.mkdir()
    shutil.copyfile(SOCKET/"pins.pcf", work/"pins.pcf")
    bench = (SOCKET/"bench.sv").read_text()
    if case == "whole":
        # IceStorm emits no ports for the 16 unused inputs. The simulation
        # socket still reads the identical stimulus, including every mask.
        bench = "".join(line for line in bench.splitlines(keepends=True) if "(mask[" not in line)
    (work/"bench.sv").write_text(bench)
    with (work/"stimulus.txt").open("w") as out:
        for _, pins in oracle.transactions():
            print(*(f"{x:x}" for x in pins.values()), file=out)


def pinout(work, source, case):
    pins = dict(re.findall(r"^set_io (\S+) (\d+)$", (work/"pins.pcf").read_text(), re.M))
    require(len(pins) == len(set(pins.values())) == 68, "wrong constraint count")
    active = {pin: "output" if name.startswith("q[") else "input" for name, pin in pins.items()
              if case == "mask" or not name.startswith("mask[")}
    ports = re.findall(r"\b(input|output) pin_(\d+)", source)
    require(len(ports) == len(active) and {p: d for d, p in ports} == active, "wrong decoded pins")
    return len(ports)


def placement(work, mapped, layout, site, fmax, case):
    settings, cells = layout["settings"], layout["cells"]
    require([settings[k] for k in ("arch.type", "arch.package", "placer", "router")] ==
            ["hx1k", "tq144", "heap", "router1"] and int(settings["route"], 2)
            and int(settings["place"], 2), "unexpected placement or routing")
    counts = dict(Counter(c["type"] for c in cells.values()))
    require(set(counts) == {"ICESTORM_RAM", "ICESTORM_LC", "SB_GB", "SB_IO"}, "unexpected cell")
    block = audit.memory(cells, "ICESTORM_RAM", False)
    memory = audit.memory(mapped["cells"], "SB_RAM40_4K", False)
    require(block["attributes"]["NEXTPNR_BEL"] == site, "wrong RAM location")
    clock = "clk$SB_IO_IN_$glb_clk"
    for port in ("RCLK", "WCLK"):
        require(memory["connections"][port] == mapped["ports"]["clk"]["bits"] and
                block["connections"][port] == layout["netnames"][clock]["bits"], "wrong clock")
    io = {name.removesuffix("$sb_io"): c["attributes"]["NEXTPNR_BEL"]
          for name, c in cells.items() if c["type"] == "SB_IO"}
    constrained = dict(re.findall(r"constrained '([^']+)' to bel '([^']+)'", (work/"route.log").read_text()))
    require(counts["SB_IO"] == len(io) == 68 and io == constrained, "wrong IO blocks")
    require(set(fmax) == {clock} and fmax[clock]["achieved"] >= fmax[clock]["constraint"] == 25,
            "clock target missed")
    # Whole-word designs must have zero uses of mask data at both stages.
    for design, wires in ((mapped, mapped["ports"]["mask"]["bits"]),
                          (layout, [cells[f"mask[{i}]$sb_io"]["connections"]["D_IN_0"][0]
                                    for i in range(16)])):
        used = {bit for cell in design["cells"].values() for port, bits in cell["connections"].items()
                if cell["port_directions"][port] == "input" for bit in bits}
        require(len(set(wires)) == 16 and len(used.intersection(wires)) == (16 if case == "mask" else 0),
                "unexpected mask consumers")
    return dict(routed=counts, fmax_MHz=fmax[clock], site=site, init_bits=4096)
