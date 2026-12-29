"""Observe the actual RAM command and output pins on each edge."""
from pathlib import Path
import re

from ..stage33b.__main__ import run
from ..stage33b.audit import declarations
from ..stage36a import audit
from ..stage36a.oracle import require
from ..stage66replay import packed
from .oracle import rows

HERE = Path(__file__).resolve().parent
PCF = HERE / "pins.pcf"
DRIVE = ("rst", "refresh", "index", "offer", "slot", "sample", "freeze")
PINS = dict(re.findall(r"^set_io (\S+) (\d+)$", PCF.read_text(), re.M))


def prepare(work, vectors):
    stimuli = (" ".join(f"{v['inputs'][key]:x}" for key in DRIVE) for v in vectors)
    (work/"stimulus.txt").write_text("\n".join(stimuli) + "\n")


def bench(work, tile):
    if tile:
        links = ", ".join(f".pin_{pin}({name})" for name, pin in PINS.items())
        design = f"Chip dut({links});"
        pins = ", ".join(f"dut.{tile}.{name}" for name in
                         ("WE", "WCLKE", "WADDR", "WDATA", "MASK"))
        probe = f'$display("W %b %b %b %b %b", {pins});'
    else:
        names = ["clk", *DRIVE, "current", "published"]
        links = ", ".join(f".{name}({name})" for name in names)
        design = f"event_log dut({links});"
        probe = ""
    (work/"bench.v").write_text(f"""module tb;
    reg clk, rst, refresh, offer, freeze;
    reg [7:0] index, slot;
    reg [15:0] sample;
    wire [15:0] current, published;
    {design}
    integer fd, cycle;
    initial begin
        fd = $fopen("stimulus.txt", "r");
        #2 clk = 0;
        cycle = 0;
        while ($fscanf(fd, "%h %h %h %h %h %h %h", {', '.join(DRIVE)}) == 7) begin
            #10;
            cycle = cycle + 1;
            {probe}
            if (cycle > 1) $display("%0d P %b %b", cycle, current, published);
            #10 clk = 1;
            #10 $display("%0d S %b %b", cycle, current, published);
            #10 clk = 0;
        end
        $display("END %0d", cycle);
    end
endmodule
""")


def simulate(work, design, vectors, model=None, cells=None, tile=None):
    bench(work, tile)
    mode = "-g2012" if design.endswith(".sv") else "-g2005"
    run(work, "iverilog", mode, "-DNO_ICE40_DEFAULT_ASSIGNMENTS", "-s", "tb",
        "-o", "run.vvp", design, *([model] if model else []), "bench.v", log=design+".warnings")
    active = audit.elaborated(work/"run.vvp")
    expected = dict(cells or {})
    if not tile:
        expected["event_log"] = 1
    require(active == expected, (design, active, expected))
    output = run(work, "vvp", "run.vvp")
    (work/(design+".trace")).write_text(output)
    lines = iter(output.splitlines())
    pending = None
    writes = at_reset = 0
    for cycle, vector in enumerate(vectors, 1):
        if tile:
            # The HX1K mapping delays write commands by one rising edge.
            key, we, enabled, index, data, mask = next(lines).split()
            require(key == "W" and we == "1" and enabled == str(int(pending is not None)),
                    f"unexpected physical enable at {cycle}: {we}, {enabled}")
            if pending is not None:
                require((int(index, 2), int(data, 2), int(mask, 2)) == (*pending, 0),
                        f"write at cycle {cycle}")
                writes += 1
                at_reset += vector["inputs"]["rst"]
            ins = vector["inputs"]
            accept = ins["offer"] and not (ins["freeze"] or ins["rst"])
            pending = (ins["slot"], packed(ins["sample"])) if accept else None
        for field, marker in (("before", "P"), ("expect", "S")):
            if field in vector:
                x = vector[field]
                target = f"{cycle} {marker} {x['current']:016b} {x['published']:016b}"
                actual = next(lines)
                require(actual == target, (design, actual, target))
    require(list(lines) == [f"END {cycle}"] and not pending, "incomplete trace or write")
    return dict(observations=cycle*2-1, writes=writes, at_reset=at_reset) if tile else cycle*2-1


def unpack(work, name, flip):
    run(work, "icepack", name+".asc", name+".bin")
    run(work, "iceunpack", name+".bin", name+".unpacked")
    run(work, "icepack", name+".unpacked", name+".roundtrip")
    require((work/(name+".bin")).read_bytes() == (work/(name+".roundtrip")).read_bytes(),
            "bitstream round trip")
    decoded = run(work, "icebox_vlog", "-D", "-d", "tq144", "-l", "-n", "Chip", name+".unpacked")
    pins = re.findall(r"\b(input|output|inout) pin_(\d+)", decoded)
    require(len(pins) == 69 and {pin: d for d, pin in pins} == {
        pin: "output" if name.startswith(("current", "published")) else "input"
        for name, pin in PINS.items()}, "wrong package pins")
    asc = (work/(name+".unpacked")).read_text()
    site = audit.decoded(decoded, asc, flip)
    (work/(name+".v")).write_text(declarations(decoded))
    return site


def physical(work, model, cells, site, vectors):
    run(work, "yosys", "-qp", "read_json routed.json; rename top event_log; write_verilog -noattr routed.v")
    observed = simulate(work, "routed.v", vectors, model, dict(cells, SB_RAM40_4K=1))
    require(unpack(work, "design", False) == site, "wrong RAM site")
    tile = "ram40_" + "_".join(re.findall(r"\d+", site))

    def read(name, expected):
        return simulate(work, name+".v", expected, model, {"SB_RAM40_4K": 1}, tile)

    clean = read("design", vectors)
    require(clean["writes"] > 0 and clean["at_reset"] > 0, "no prior write landed on reset")
    original = (work/"design.unpacked").read_text()
    old, new = (audit.expected_init(flip)["INIT_A"] for flip in (False, True))
    require(old ^ new == (1 << 221) and original.count(f"{old:064x}") == 1, "wrong fault site")
    (work/"fault.asc").write_text(original.replace(f"{old:064x}", f"{new:064x}"))
    require(unpack(work, "fault", True) == site, "fault moved block")
    bad = rows(flip=True)
    require(read("fault", bad) == clean, "image fault changed write commands")
    first = next(i for i, (a, b) in enumerate(zip(vectors, bad, strict=True), 1) if a != b)
    require(first == 175 and vectors[first-1]["expect"]["current"] ^ bad[first-1]["expect"]["current"]
            == 1 << 11, "wrong first fault")
    require(read("design", vectors) == clean, "recovery failure")
    return dict(routed=observed, chip=clean, init_fault_cycle=first, recovered=True)
