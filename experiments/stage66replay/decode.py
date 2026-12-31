"""Recover I/O, logic and hard RAM from the packed image, then check the route."""
import json
import re
import shutil

from xumi_tools.coverage import require
from ..stage33b.audit import declarations, drivers, sites
from ..stage33b.__main__ import digest, run
from ..stage36a.audit import elaborated
from ..stage60ram import MODEL
from ..stage66route.audit import hardware
from ..stage66route.__main__ import portable
from . import INPUTS, PCF, bench, compare, socket, word


def change_mode(asc, x, y):
    # HX1K RAMT CBIT_2, low bit of READ_MODE (IceStorm B3[7]).
    head, tile = asc.split(f".ramt_tile {x} {int(y)+1}\n")
    rows = tile.splitlines(keepends=True)
    line = rows[3]
    require(re.fullmatch("[01]{42}\n", line) and line[7] == "0", "different RAMT tile")
    rows[3] = line[:7] + "1" + line[8:]
    return head + f".ramt_tile {x} {int(y)+1}\n" + "".join(rows)


def audit_chip(source, asc, fault):
    pins = socket()
    ports = re.findall(r"\b(input|output|inout) pin_(\d+)", source)
    require(len(ports) == 65 and dict((pin, d) for d, pin in ports) ==
            {pin: "input" if k.split("[")[0] in INPUTS else "output" for k, pin in pins.items()},
            "wrong TQ144 pins or directions")
    [(x, y)] = re.findall(r"^// RAM TILE (\d+) (\d+)$", source, re.M)
    addr = ["1'b0"]*3 + ["pin_" + pins[f"address[{i}]"] for i in reversed(range(8))]
    require(source.count("SB_RAM40_4K") == 1 and "SB_RAM40_4K #(" in source
            and f") ram40_{x}_{y} (" in source and f".READ_MODE({int(fault)})" in source
            and ".WRITE_MODE(0)" in source and ".RCLK(pin_61)" in source
            and ".WCLK(pin_61)" in source and ".RCLKE(pin_98)" in source
            and ".RADDR({" + ", ".join(addr) + "})" in source, "RAM mode or pins")
    data = asc.split(f".ram_data {x} {y}\n")[1].splitlines()[:16]
    init = re.findall(r"\.INIT_([0-9A-F])\(256'h([0-9a-f]{64})\)", source)
    require(data == ["0"*64]*16 and init == [(f"{i:X}", data[i]) for i in range(16)],
            "unpacked RAM contents")
    return x, y


def audit_route(route, work, site):
    require((route / "design.pcf").read_bytes() == PCF.read_bytes(), "changed fixture")
    top = json.loads((route / "routed.json").read_bytes())["modules"]["top"]
    require(hardware(top, json.loads((route / "report.json").read_bytes())) == site, "RAM moved")
    # The constant-zero LC decodes as a literal. All other sites must be present.
    cells = top["cells"]
    require(not any(int(value, 2) for value in cells.pop("$PACKER_GND")["parameters"].values()),
            "unexpected ground cell")
    layout = sites(cells, (work / "chip.v").read_text())
    files = {"design.asc": digest(route / "design.asc"), "routed.json@YOSYS": portable(route / "routed.json")}
    return dict(sites=layout, files=files)


def audit_drivers(work, decoder, source):
    strict = run(work, "icebox_vlog", "-D", *decoder, status=1, log="strict.log")
    error = (work / "strict.log").read_text()
    # The strict run adds driver comments. It must describe identical logic.
    def code(text):
        return [line for line in text.splitlines() if not line.startswith("//")]

    require(code(source) == code(strict), "different strict decoder data")
    names = drivers(re.sub(r"^(assign \w+) +=", r"\1 =", source, flags=re.M), error)
    require(len(names) == 8 and all(re.fullmatch(r"n\d+", n) for n in names), "new -D result")
    check = ("read_verilog -lib -DNO_ICE40_DEFAULT_ASSIGNMENTS cells_sim.v; read_verilog {}; "
             "hierarchy -check -top Chip; proc; check -assert; scc -expect 0")
    run(work, "yosys", "-qp", check.format("chip.v"), log="drivers.log")
    # Exercise the independent checker on one real missing assignment.
    bad, n = re.subn(rf"^assign {names[0]} += .*;$", "", source, flags=re.M)
    require(n == 1, "missing fault location")
    (work / "disconnected.v").write_text(bad)
    run(work, "yosys", "-qp", check.format("disconnected.v"), status=1, log="missing.log")
    require(f"Chip.\\{names[0]} is used but has no driver" in (work / "missing.log").read_text(),
            "independent driver check failed to catch disconnection")
    return dict(strict_exit=1, carry_assignments=names, removed_and_detected=names[0])


def replay(work, model, rows, *, fault=False):
    run(work, "iceunpack", "chip.bin", "unpacked.asc")
    run(work, "icepack", "unpacked.asc", "copy.bin")
    require((work / "chip.bin").stat().st_size == 32220 and
            (work / "chip.bin").read_bytes() == (work / "copy.bin").read_bytes(), "round trip")
    decoder = ("-d", "tq144", "-l", "-n", "Chip", "unpacked.asc")
    source = run(work, "icebox_vlog", *decoder)
    (work / "chip.v").write_text(source)
    asc = (work / "unpacked.asc").read_text()
    x, y = audit_chip(source, asc, fault)
    if fault:
        require(asc == (work / "changed.asc").read_text() and source ==
                (work.parent / "chip.v").read_text().replace(".READ_MODE(0)", ".READ_MODE(1)"),
                "extra changes in injected configuration")
    shutil.copyfile(model, work / "cells_sim.v")
    require(digest(work / "cells_sim.v") == MODEL, "different RAM model")
    proof = audit_drivers(work, decoder, source)
    (work / "compiled.v").write_text(declarations(source))
    (work / "bench.v").write_text(bench(f"ram40_{x}_{y}"))
    (work / "stimulus.txt").write_text("".join(word(r["inputs"])+"\n" for r in rows))
    run(work, "iverilog", "-g2005", "-DNO_ICE40_DEFAULT_ASSIGNMENTS", "-s", "tb",
        "-o", "chip.vvp", "compiled.v", "cells_sim.v", "bench.v", log="compile.log")
    require(elaborated(work / "chip.vvp") == {"SB_RAM40_4K": 1}, "missing executed RAM")
    trace = run(work, "vvp", "chip.vvp")
    (work / "trace.txt").write_text(trace)
    result = compare(rows, trace, fault)
    files = {k: digest(work / k) for k in ("chip.bin", "unpacked.asc", "chip.v", "compiled.v")}
    return dict(site=f"X{x}/Y{y}/ram", read_mode=int(fault), write_mode=0, drivers=proof,
                files=files), result


def inject(work):
    [(x, y)] = re.findall(r"^// RAM TILE (\d+) (\d+)$", (work / "chip.v").read_text(), re.M)
    asc = change_mode((work / "unpacked.asc").read_text(), x, y)
    fault = work / "fault"
    fault.mkdir()
    (fault / "changed.asc").write_text(asc)
    run(fault, "icepack", "changed.asc", "chip.bin")
    return fault
