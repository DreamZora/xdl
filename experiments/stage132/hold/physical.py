"""Pin the same logical harness to HX8K and check writes in the decoded bitstream."""

from collections import Counter

from experiments.stage33b.__main__ import run
from experiments.stage66replay import packed
from experiments.stage78lang import require, word
from experiments.stage78lang.replay import bench
from experiments.stage119.device.__main__ import MODEL, SHARE, timing
from experiments.stage119.device.pins import PINS, unpack
from experiments.verified_system.check import INPUT, OUTPUT, cells


def writes(pins):
    if pins["rst"]:
        return None
    if pins["sample"]:
        address, data, mask = pins["slot"], pins["pair"], pins["lanes"]
    elif pins["patch"]:
        address, lane = divmod(pins["byte_id"], 2)
        data = pins["value"] * 257
        mask = pins["bits_on"] << (8 * lane)
    else:
        return None
    return (address, packed(data), packed(mask ^ 65535)) if mask else None


def pins_at_tiles(rows, observed, tiles):
    # Check each full read trajectory instead of assuming tile order.
    commands = [pins for pins, _ in rows if not pins["clk"]]
    readers = {"stream": ("play", "offset"), "view": ("inspect", "probe")}
    expected_read = {out: [(p[en], p[addr] // 2) for p in commands]
                     for out, (en, addr) in readers.items()}
    routed = {}
    count = resets = 0
    for lane, tile in enumerate(tiles):
        reads = []
        pending = None
        for i, (p, raw) in enumerate(zip(commands, observed, strict=True), 1):
            start = lane * len(PINS)
            ports = dict(zip(PINS, raw[start:start + len(PINS)], strict=True))
            require(ports["RE"] == ports["WE"] == "1", (tile, i, ports))
            reads.append((int(ports["RCLKE"], 2), int(ports["RADDR"], 2)))
            require(ports["WCLKE"] == str(int(pending is not None)), (tile, i, ports, pending))
            if pending is not None:
                actual = tuple(int(ports[key], 2) for key in ("WADDR", "WDATA", "MASK"))
                require(actual == pending, (tile, i, pending, actual))
                count += 1
                resets += p["rst"]
            pending = writes(p)
        require(pending is None, "undrained write")
        out, = [key for key, trajectory in expected_read.items() if reads == trajectory]
        routed[out] = tile
    require(len(routed) == len(tiles) and "stream" in routed, routed)
    return dict(readers=routed, writes=count, writes_at_reset=resets)


def physical(work, job):
    board = INPUT + OUTPUT + "A11 A16 A2 A6 A9 B10 B12 B14 B16 B2 B4 B6 B8 C10 C12 C14".split()
    names = [k if w == 1 else f"{k}[{i}]" for k, w in (job.inputs | job.outputs).items() for i in range(w)]
    (work/"bank.pcf").write_text("".join(f"set_io {name} {pin}\n" for name, pin in
                                        zip(names, board[:len(names)], strict=True)))
    run(work, "yosys", "-qp", "read_verilog -sv dut.sv; synth_ice40 -device hx -top recorder "
        "-json mapped.json; check -assert; write_verilog -noattr mapped.v")
    mapped = Counter(cell["type"] for cell in cells(work/"mapped.json", "recorder").values())
    mapped.pop("$scopeinfo", None)
    args = [] if str(SHARE) == "/usr/share" else [
        "bwrap", "--ro-bind", "/", "/", "--bind", work, work, "--ro-bind", SHARE, "/usr/share"]
    run(work, *args, "nextpnr-ice40", "--hx8k", "--package", "ct256", "--pcf", "bank.pcf",
        "--threads", "1", "--seed", "41", "--placer", "heap", "--router", "router1", "--freq", "25",
        "--json", "mapped.json", "--report", "timing.json", "--write", "routed.json", "--asc", "pins.asc")
    placed = cells(work/"routed.json", "top")
    used = Counter(c["type"] for c in placed.values())
    sites = [c["attributes"]["NEXTPNR_BEL"] for _, c in sorted(placed.items()) if c["type"] == "ICESTORM_RAM"]
    require(mapped["SB_RAM40_4K"] == len(sites) > 0 and used["SB_IO"] == len(names), (mapped, used))
    tiles = unpack(work, sites)
    bits = ["".join(word(pins[k], w) for k, w in job.inputs.items()) for pins, _ in job.rows]
    (work/"rows.txt").write_text("\n".join(bits) + "\n")
    for name, top, probes in (("mapped", "recorder", ()), ("chip", "Chip", tiles)):
        tb = bench(job.inputs, job.outputs, top, len(bits))
        if probes:
            signals = ", ".join(f"dut.{tile}.{pin}" for tile in probes for pin in PINS)
            fmt = " ".join(["%b"] * len(probes) * len(PINS))
            probe = f'if (!clk) $display("{fmt}", {signals});'
            tb = tb.replace("#1; $display", f"#1; {probe} $display")
        (work/"bench.v").write_text(tb)
        run(work, "iverilog", "-g2005", "-DNO_ICE40_DEFAULT_ASSIGNMENTS", "-s", "bench",
            "-o", "run.vvp", name+".v", MODEL, "bench.v")
        trace = run(work, "vvp", "run.vvp")
        (work/(name+".trace")).write_text(trace)
        events = iter(trace.splitlines())
        observed = []
        for i, (pins, expected) in enumerate(job.rows):
            if probes and not pins["clk"]:
                observed.append(next(events).split())
            actual = next(events).split()
            wanted = list(expected.values()) if i else ["0" * n for n in job.outputs.values()]
            require(actual == wanted, (name, i, expected, actual))
        require(not list(events), "extra model observations")
    return dict(mapped=mapped, packed_lc=used["ICESTORM_LC"], sites=sites,
                **timing(work), **pins_at_tiles(job.rows, observed, tiles))
