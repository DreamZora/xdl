"""Verify ordered byte writes on miniature RTL and real 256 × 16 HX8K layouts."""
import argparse
from collections import Counter
import json
from pathlib import Path
from types import SimpleNamespace

from experiments.stage33b.__main__ import run
from experiments.stage36a.audit import elaborated
from experiments.stage36a.oracle import require
from experiments.stage39c.hardware import bench, pack
from experiments.stage66replay import packed
from experiments.stage101.devices.boot import count
from experiments.stage119.__main__ import check_model, replay
from experiments.stage119.device.__main__ import MODEL, SHARE, timing
from experiments.stage119.device.pins import PINS, unpack
from experiments.verified_system.check import INPUT, OUTPUT, cells
from .oracle import OUTPUTS, inputs, samples


HERE = Path(__file__).resolve().parent


def prepare(work, rows):
    ports = dict(clk=1, **inputs(256), **OUTPUTS)
    names = [k if w == 1 else f"{k}[{i}]" for k, w in ports.items() for i in range(w)]
    (work / "bank.pcf").write_text("".join(f"set_io {k} {pin}\n" for k, pin in
                                           zip(names, (INPUT + OUTPUT)[:len(names)], strict=True)))
    (work / "pins.txt").write_text("".join(pack(inputs(256), row["inputs"]) + "\n" for row in rows))
    for row in rows:
        for phase in ("before", "after"):
            if row[phase]:
                for k, word in row[phase].items():
                    require(word["known"] == (1 << OUTPUTS[k]) - 1, ("uninitialized", k))
                    row[phase][k] = word["value"]
    return len(names)


def physical_write(row, block):
    """The writer's preceding grant drives this tile. A and B share in the arbiter."""
    if not row or not row["before"]:
        return None
    granted = row["before"]["grant"]
    if not granted:
        return None
    i = int(granted == 2) if len(block) == 1 else "ab".index(block[0])
    if not granted >> i & 1:
        return None
    p = row["inputs"]
    mask = p["mask"] >> (2*i)
    enabled = (255 if mask & 1 else 0) | (65280 if mask & 2 else 0)
    return (p["addr"] >> (8*i) & 255, packed(p["data"] >> (16*i)), packed(enabled ^ 65535))


def simulate(work, file, top, inventory, rows, probes=None):
    probes = probes or {}
    source = bench(SimpleNamespace(top=top, inputs=inputs(256), outputs=OUTPUTS))
    taps = []
    for tile in probes.values():
        outputs = ", ".join(f"dut.{tile}.{k}" for k in PINS)
        taps.append(f'$display("{" ".join(["%b"] * len(PINS))}", {outputs});')
    source = source.replace("if (n)", "\n            ".join([*taps, "if (n)"]))
    (work / "bench.v").write_text(source)
    run(work, "iverilog", "-g2005", "-DNO_ICE40_DEFAULT_ASSIGNMENTS", "-s", "tb",
        "-o", "check", file + ".v", MODEL, "bench.v", log=file + ".warnings")
    require(elaborated(work / "check") == inventory, (file, "model inventory"))
    text = run(work, "vvp", "check")
    (work / (file + ".trace")).write_text(text)
    lines = iter(text.splitlines())
    previous = None
    writes = Counter()
    at_reset = 0
    for cycle, row in enumerate(rows, 1):
        p = row["inputs"]
        for block, tile in probes.items():
            pins = dict(zip(PINS, next(lines).split(), strict=True))
            i = "ab".index(block[-1])
            read = int(not p["rst"]) & (p["re"] >> i), p["addr"] >> (8*i) & 255
            require(pins["WE"] == pins["RE"] == "1"
                    and (int(pins["RCLKE"], 2), int(pins["RADDR"], 2)) == read,
                    (tile, cycle, "read", pins, read))
            pending = physical_write(previous, block)
            require(pins["WCLKE"] == str(int(pending is not None)), (tile, cycle, "enable", pins))
            if pending:
                landed = tuple(int(pins[k], 2) for k in ("WADDR", "WDATA", "MASK"))
                require(landed == pending, (tile, cycle, "write", landed, pending))
                writes[block] += 1
                at_reset += p["rst"]
        for phase in ("before", "after"):
            if row[phase]:
                actual = next(lines)
                expected = phase + " " + pack(OUTPUTS, row[phase])
                require(actual == expected, (file, cycle, actual, expected))
        previous = row
    require(not list(lines) and not previous["before"]["grant"], "incomplete trace")
    return dict(observations=2 * len(rows) - 1, writes=writes, at_reset=at_reset)


def route(work):
    launcher = []
    if SHARE != Path("/usr/share"):
        launcher = ["bwrap", "--ro-bind", "/", "/", "--bind", work, work,
                    "--ro-bind", SHARE, "/usr/share"]
    run(work, *launcher, "nextpnr-ice40", "--hx8k", "--package", "ct256", "--pcf", "bank.pcf",
        "--threads", "1", "--seed", "41", "--placer", "heap", "--router", "router1",
        "--freq", "25", "--json", "mapped.json", "--report", "timing.json", "--write",
        "routed.json", "--asc", "pins.asc", log="route.log")
    run(work, "yosys", "-qp", "read_json routed.json; write_verilog -noattr routed.v")
    return cells(work / "routed.json", "top")


def exercise(work, compiler, top):
    work.mkdir()
    dual = top == "dual_port"
    cmd = [compiler, HERE / (top + ".xdl")]
    rows, stats = samples(dual, 3)
    costs = replay(work, cmd + ["-P", "D=3"], top, inputs(3), OUTPUTS, rows)
    result = dict(small=dict(counts=stats, generic=costs))

    rows, stats = samples(dual, 256)
    diff = check_model(work, cmd, rows, OUTPUTS)
    require(not diff, (top, diff))
    io = prepare(work, rows)
    run(work, *cmd, "--emit", "rtlil", "-o", "words.il")
    run(work, "yosys", "-qp", f"read_rtlil words.il; synth_ice40 -top {top} -device hx -nocarry "
        "-json mapped.json; check -assert; write_verilog -noattr mapped.v")
    mapped = count(cells(work / "mapped.json", top))
    blocks = ("aa", "ab", "ba", "bb") if dual else ("a", "b")
    require(mapped["SB_RAM40_4K"] == len(blocks), mapped)
    simulate(work, "mapped", top, {**mapped, top: 1}, rows)
    placed = route(work)
    routed = count(placed)
    require(routed["ICESTORM_RAM"] == len(blocks) and routed["SB_IO"] == io, routed)
    simulate(work, "routed", "top", dict(routed, top=1, SB_RAM40_4K=len(blocks)), rows)
    sites = {k: placed[k + ".0.0_RAM"]["attributes"]["NEXTPNR_BEL"] for k in blocks}
    probes = dict(zip(blocks, unpack(work, sites.values()), strict=True))
    chip = simulate(work, "chip", "Chip", {"SB_RAM40_4K": len(blocks)}, rows, probes)
    require(sum(chip["writes"].values()) == 2 * (stats["writes_0"] + stats["writes_1"]), chip)
    result.update(counts=stats, mapped=mapped, routed=routed, sites=sites, chip=chip, **timing(work))
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    root = args.out.resolve()
    root.mkdir(parents=True)
    results = {}
    for name in ("arbitrated", "dual_port"):
        results[name] = exercise(root / name, args.compiler.resolve(strict=True), name)
        print(name, results[name]["counts"], results[name]["chip"], flush=True)
    (root / "results.json").write_text(json.dumps(results, indent=2, sort_keys=True) + "\n")
