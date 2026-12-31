"""Trace the decoded HX8K palette at every active read and physical write edge."""
from collections import Counter
from types import SimpleNamespace

from experiments.stage33b.__main__ import run
from experiments.stage36a.audit import elaborated
from experiments.stage36a.oracle import require
from experiments.stage39c.hardware import bench, pack
from experiments.stage66replay import packed
from experiments.stage101.devices.boot import count
from experiments.stage119.__main__ import check_model
from experiments.stage119.device.__main__ import MODEL, timing
from experiments.stage119.device.pins import PINS, unpack
from experiments.stage132.physical.__main__ import route
from experiments.verified_system.check import INPUT, OUTPUT, cells
from .oracle import OUTPUTS, palette, ports


INPUTS = ports(256)


def prepare(work, rows):
    pins = dict(clk=1, **INPUTS, **OUTPUTS)
    names = [k if w == 1 else f"{k}[{i}]" for k, w in pins.items() for i in range(w)]
    (work / "bank.pcf").write_text("".join(f"set_io {name} {pin}\n" for name, pin in
                                          zip(names, (INPUT + OUTPUT)[:len(names)], strict=True)))
    (work / "pins.txt").write_text("".join(pack(INPUTS, row["inputs"]) + "\n" for row in rows))
    return len(names)


def probe_bench(top, tiles):
    """Latch each write address before the edge, then inspect the same model row."""
    source = bench(SimpleNamespace(top=top, inputs=INPUTS, outputs=OUTPUTS))
    taps, written, addresses = [], [], []
    for tile in tiles:
        ram = f"dut.{tile}"
        addr = f"addr_{tile}"
        addresses.append(f"reg [7:0] {addr};")
        taps.append(f"{addr} = {ram}.WADDR[7:0];")
        signals = ", ".join([*(f"{ram}.{k}" for k in PINS), f"{ram}.memory[{addr}]"])
        taps.append(f'$display("{" ".join(["%b"] * (len(PINS)+1))}", {signals});')
        written.append(f'$display("%b", {ram}.memory[{addr}]);')
    return (source.replace("initial begin", "\n    ".join([*addresses, "initial begin"]))
            .replace("if (n)", "\n            ".join([*taps, "if (n)"]))
            .replace('$display("after', "\n            ".join([*written, '$display("after'])))


def simulate(work, name, top, inventory, rows, ledger, tiles, parallel):
    (work / "bench.v").write_text(probe_bench(top, tiles.values()))
    run(work, "iverilog", "-g2005", "-DNO_ICE40_DEFAULT_ASSIGNMENTS", "-s", "tb",
        "-o", "check", name + ".v", MODEL, "bench.v", log=name + ".warnings")
    require(elaborated(work / "check") == inventory, (name, "unexpected elaborated cells"))
    trace = run(work, "vvp", "check")
    (work / (name + ".trace")).write_text(trace)
    lines = iter(trace.splitlines())
    writes = Counter()
    at_reset = reads = partial = 0
    pending = {}
    for cycle, (row, accepted) in enumerate(zip(rows, ledger, strict=True), 1):
        inputs = row["inputs"]
        expected_words = {}
        for (w, r), tile in tiles.items():
            pins = dict(zip((*PINS, "old"), next(lines).split(), strict=True))
            read = int(not inputs["rst"]) & (inputs["re"] >> r), (inputs["ra"] >> (9*r+1)) & 255
            require(pins["WE"] == pins["RE"] == "1" and
                    (int(pins["RCLKE"], 2), int(pins["RADDR"], 2)) == read,
                    (tile, cycle, "read", pins, read))
            reads += read[0]
            expected_words[tile] = pins["old"]
            require(pins["WCLKE"] == str(int(w in pending)), (tile, cycle, "WCLKE", pins))
            if w in pending:
                addr, word, mask = pending[w]
                enabled = (255 if mask & 1 else 0) | (65280 if mask & 2 else 0)
                target = addr, packed(word), packed(enabled ^ 65535)
                actual = tuple(int(pins[k], 2) for k in ("WADDR", "WDATA", "MASK"))
                require(actual == target, (tile, cycle, "write", actual, target))
                new = (int(pins["old"], 2) & target[2]) | (target[1] & ~target[2])
                expected_words[tile] = f"{new:016b}"
                partial += mask != 3
                writes[tile] += 1
                at_reset += inputs["rst"]
        # The HX8K mapping pipelines every accepted write to the following edge.
        pending = {(i if parallel else 0): (a, d, m) for i, a, d, m in accepted}
        require(len(accepted) == len(pending), "multiple accepted writes to a shared bank")
        for phase in ("before", "after"):
            if phase == "after":
                for tile, want in expected_words.items():
                    word = next(lines)
                    require(word == want, (tile, cycle, "contents", word, want))
            if row[phase] is not None:
                expected = phase + " " + pack(OUTPUTS, {k: v["value"] for k, v in row[phase].items()})
                actual = next(lines)
                require(actual == expected, (name, cycle, actual, expected))
    require(not pending and not list(lines), "incomplete trace")
    return dict(observations=2 * len(rows) - 1, writes=writes, at_reset=at_reset,
                partial=partial, reads=reads)


def physical(work, compiler, xumi, parallel):
    work.mkdir()
    top = xumi.stem
    rows, ledger, stats = palette(256, parallel)
    require(stats["unknown"] == 0, "read before initialization")
    diff = check_model(work, [compiler, xumi], rows, OUTPUTS)
    require(not diff, (top, diff))
    pin_count = prepare(work, rows)
    run(work, compiler, xumi, "--emit", "rtlil", "-o", "words.il")
    run(work, "yosys", "-qp", "read_rtlil words.il; synth_ice40 -device hx -nocarry "
        "-json mapped.json; check -assert; write_verilog -noattr mapped.v")
    mapped = count(cells(work / "mapped.json", top))
    banks = [(w, r) for w in range(2 if parallel else 1) for r in range(2)]
    require(mapped["SB_RAM40_4K"] == len(banks), mapped)
    simulate(work, "mapped", top, {**mapped, top: 1}, rows, ledger, {}, parallel)
    placed = route(work)
    routed = count(placed)
    require(routed["ICESTORM_RAM"] == len(banks) and routed["SB_IO"] == pin_count, routed)
    model = dict(routed, top=1, SB_RAM40_4K=len(banks))
    simulate(work, "routed", "top", model, rows, ledger, {}, parallel)
    sites = {f"bank_{w}_{r}": placed[f"bank_{w}_{r}.0.0_RAM"]["attributes"]["NEXTPNR_BEL"]
             for w, r in banks}
    tiles = dict(zip(banks, unpack(work, sites.values()), strict=True))
    chip = simulate(work, "chip", "Chip", {"SB_RAM40_4K": len(banks)}, rows, ledger, tiles, parallel)
    actual = sum(chip["writes"].values())
    require(actual == 2 * (stats["accepted_0"] + stats["accepted_1"])
            and 2*actual - chip["partial"] == 2*stats["bytes"]
            and chip["reads"] == (2 if parallel else 1)*stats["reads"]
            and chip["at_reset"] == (8 if parallel else 4), chip)
    return dict(counts=stats, mapped=mapped, routed=routed, sites=sites, chip=chip, **timing(work))
