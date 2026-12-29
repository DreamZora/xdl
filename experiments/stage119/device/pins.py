"""Check the original iCE40 model at the mapped, routed and decoded boundaries."""
import re

from experiments.stage33b.__main__ import run
from experiments.stage36a.audit import elaborated
from experiments.stage36a.oracle import require
from experiments.stage66replay import packed
from experiments.verified_system.check import INPUT, OUTPUT

INPUTS = ("rst", "re", "raddr", "we", "waddr", "wdata", "mask")
PINS = ("RE", "RCLKE", "RADDR", "WE", "WCLKE", "WADDR", "WDATA", "MASK")


def prepare(work, rows, readers):
    # Keep all common bit positions on identical pins across the four routes.
    widths = dict(clk=1, rst=1, we=1, waddr=8, wdata=16, mask=16, re=2, raddr=16, q=32)
    names = [k if w == 1 else f"{k}[{i}]" for k, w in widths.items() for i in range(w)]
    board = dict(zip(names, (INPUT + OUTPUT)[:len(names)], strict=True))
    widths.update(re=readers, raddr=8*readers, q=16*readers)
    assignments = []
    for k, w in widths.items():
        for i in range(w):
            key = k if w == 1 else f"{k}[{i}]"
            pin = board["re[0]" if key == "re" else key]
            assignments.append(f"set_io {key} {pin}\n")
    (work/"bank.pcf").write_text("".join(assignments))
    (work/"stimulus.txt").write_text("".join(
        " ".join(f"{row['inputs'][p]:x}" for p in INPUTS) + "\n" for row in rows))
    return len(assignments)


def bench(work, readers, tiles):
    probes = []
    for tile in tiles:
        pins = ", ".join(f"dut.{tile}.{name}" for name in PINS)
        probes.append(f'$display("{" ".join(["%b"] * len(PINS))}", {pins});')
    (work/"bench.v").write_text(f"""module tb;
    reg clk, rst, we;
    reg [{readers-1}:0] re;
    reg [{8 * readers-1}:0] raddr;
    reg [7:0] waddr;
    reg [15:0] wdata, mask;
    wire [{16 * readers-1}:0] q;
    {"Chip" if tiles else "bank"} dut(.clk(clk), .rst(rst), .re(re), .raddr(raddr),
        .we(we), .waddr(waddr), .wdata(wdata), .mask(mask), .q(q));
    integer fd, step;
    initial begin
        fd = $fopen("stimulus.txt", "r");
        #2 clk = 0;
        step = 0;
        while ($fscanf(fd, "%h %h %h %h %h %h %h", {', '.join(INPUTS)}) == 7) begin
            #10;
            step = step + 1;
            {" ".join(probes)}
            if (step > 1) $display("%0d before %b", step, q);
            #10 clk = 1;
            #10 $display("%0d expect %b", step, q);
            #10 clk = 0;
        end
        $display("END %0d", step);
    end
endmodule
""")


def simulate(work, name, model, rows, readers, counts, tiles=()):
    bench(work, readers, tiles)
    run(work, "iverilog", "-g2005", "-DNO_ICE40_DEFAULT_ASSIGNMENTS", "-s", "tb",
        "-o", "run.vvp", name+".v", model, "bench.v", log=name+".warnings")
    require(elaborated(work/"run.vvp") == counts, f"{name}: unexpected model inventory")
    trace = run(work, "vvp", "run.vvp")
    (work/(name+".trace")).write_text(trace)
    return check(trace, rows, readers, tiles)


def check(trace, rows, readers, tiles):
    lines = iter(trace.splitlines())
    pending = None
    writes = resets = 0
    for cycle, row in enumerate(rows, 1):
        p = row["inputs"]
        for lane, tile in enumerate(tiles):
            ports = dict(zip(PINS, next(lines).split(), strict=True))
            expected_read = (p["re"] >> lane) & 1, (p["raddr"] >> (8*lane)) & 255
            require(ports["RE"] == ports["WE"] == "1" and
                    (int(ports["RCLKE"], 2), int(ports["RADDR"], 2)) == expected_read,
                    ("read", cycle, tile, ports))
            require(ports["WCLKE"] == str(int(pending is not None)), ("write enable", cycle, tile, ports))
            if pending is not None:
                actual = tuple(int(ports[k], 2) for k in ("WADDR", "WDATA", "MASK"))
                require(actual == pending, ("write data", cycle, tile, actual, pending))
                writes += 1
                resets += p["rst"]
        # The write command reaches each physical tile one edge after acceptance.
        pending = None
        if not p["rst"] and p["we"] and p["mask"]:
            pending = p["waddr"], packed(p["wdata"]), packed(p["mask"] ^ 0xffff)
        for phase in ("before", "expect"):
            if phase in row:
                expected = f"{cycle} {phase} {row[phase]['q']:0{readers*16}b}"
                actual = next(lines)
                require(actual == expected, (actual, expected))
    require(not pending and list(lines) == [f"END {cycle}"], "unfinished trace")
    if tiles:
        return dict(observations=cycle*2-1, tile_writes=writes, writes_at_reset=resets)
    return cycle*2-1


def unpack(work, sites):
    run(work, "icepack", "pins.asc", "chip.bin")
    run(work, "iceunpack", "chip.bin", "chip.asc")
    run(work, "icepack", "chip.asc", "chip.copy")
    require((work/"chip.bin").read_bytes() == (work/"chip.copy").read_bytes(), "bitstream drift")
    chip = run(work, "icebox_vlog", "-D", "-d", "ct256", "-c", "-p", "bank.pcf", "-n", "Chip", "chip.asc")
    (work/"chip.v").write_text(chip)
    tiles = ["ram40_" + "_".join(re.findall(r"\d+", site)) for site in sites]
    require(sorted(tiles) == sorted(re.findall(r"\) (ram40_\d+_\d+) \(", chip)), "physical RAM positions")
    for pin in ("WCLK(clk)", "RCLK(clk)", "READ_MODE(0)", "WRITE_MODE(0)"):
        require(chip.count("."+pin) == len(tiles), f"incorrect physical {pin}")
    return tiles
