"""Generate both contracts, route the same pins and replay logical and physical writes."""
import argparse
import json
from pathlib import Path
from shutil import which
from types import SimpleNamespace

from experiments.stage33b.__main__ import run
from experiments.stage36a.audit import elaborated
from experiments.stage36a.oracle import require
from experiments.stage39c.hardware import bench, pack
from experiments.stage66replay import packed
from experiments.stage101.devices.boot import count
from experiments.stage119.device.__main__ import MODEL, timing
from experiments.stage119.device.pins import PINS, unpack
from experiments.stage132.physical.__main__ import route
from experiments.verified_system.check import INPUT, OUTPUT, cells
from .oracle import INPUTS, OUTPUTS, samples

HERE = Path(__file__).resolve().parent


def prepare(work, rows):
    ports = dict(clk=1, **INPUTS, **OUTPUTS)
    names = [k if w == 1 else f"{k}[{i}]" for k, w in ports.items() for i in range(w)]
    (work / "bank.pcf").write_text("".join(f"set_io {k} {pin}\n" for k, pin in
                                           zip(names, (INPUT + OUTPUT)[:len(names)], strict=True)))
    (work / "pins.txt").write_text("".join(pack(INPUTS, row["inputs"]) + "\n" for row in rows))
    with (work / "events.jsonl").open("w") as stream:
        for row in rows:
            for level, phase in enumerate(("before", "after")):
                event = dict(inputs=dict(row["inputs"], clk=level))
                if row[phase]:
                    event["expect"] = row[phase]
                print(json.dumps(event), file=stream)
    return len(names)


def accepted(row, writer):
    if not row["before"]:
        return None
    grant = row["before"]["grant"]
    if writer is None:  # One shared write bus.
        require(grant != 3, "simultaneous grant with only one write port")
        writer = int(grant == 2)
    if not grant >> writer & 1:
        return None
    p = row["inputs"]
    mask = p["mask"] >> (2 * writer)
    enabled = (255 if mask & 1 else 0) | (65280 if mask & 2 else 0)
    return (p["wa"] >> (8 * writer) & 255, p["data"] >> (16 * writer) & 65535, enabled)


def check_pins(row, cycle, block, line):
    pins = dict(zip(PINS, line.split(), strict=True))
    _, reader = block
    p = row["inputs"]
    reading = int(not p["rst"]) & (p["re"] >> reader)
    address = p["ra"] >> (9 * reader + 1) & 255
    require(pins["WE"] == pins["RE"] == "1"
            and (int(pins["RCLKE"], 2), int(pins["RADDR"], 2)) == (reading, address),
            (block, cycle, "read", pins, reading, address))
    if pins["WCLKE"] == "1":
        # Decode the actual address, bit-reversed lanes and active-low mask.
        address, data, mask = (int(pins[k], 2) for k in ("WADDR", "WDATA", "MASK"))
        return address, packed(data), packed(mask ^ 65535)
    require(pins["WCLKE"] == "0", (cycle, block, "unknown enable"))


def replay_writes(work, compiler, traces):
    writes, bits = {}, {}
    for bank, trace in traces.items():
        path = work / (bank + ".json")
        path.write_text(json.dumps(trace))
        report = json.loads(run(work, compiler, "replay", "writes", path))
        require(report["status"] == "matched"
                and report["accepted"] == report["observed"] == len(trace["observed"])
                and report["enabled_bits"] == report["observed_bits"], (bank, report))
        writes[bank] = report["observed"]
        bits[bank] = report["enabled_bits"]
    # A duplicated write has no effect on final memory. It must still fail.
    bad = work / "duplicate.json"
    trace = traces["bank_0_0"]
    observed = trace["observed"]
    bad.write_text(json.dumps(dict(trace, observed=[observed[0], *observed])))
    fault = json.loads(run(work, compiler, "replay", "writes", bad, status=1))["first"]
    require(fault["kind"] == "duplicate" and fault["event"] == observed[0][0]
            and fault["accepted_at"] == trace["accepted"][0][0], fault)
    return dict(writes=writes, bits=bits, duplicate_event=fault["event"])


def simulate(work, name, top, inventory, rows, probes=None):
    probes = probes or {}
    source = bench(SimpleNamespace(top=top, inputs=INPUTS, outputs=OUTPUTS))
    taps = []
    for _, tile in probes.values():
        outputs = ", ".join(f"dut.{tile}.{k}" for k in PINS)
        taps.append(f'$display("{" ".join(["%b"] * len(PINS))}", {outputs});')
    source = source.replace("if (n)", "\n            ".join([*taps, "if (n)"]))
    (work / "bench.v").write_text(source)
    run(work, "iverilog", "-g2005", "-DNO_ICE40_DEFAULT_ASSIGNMENTS", "-s", "tb",
        "-o", "check", name + ".v", MODEL, "bench.v", log=name + ".warnings")
    require(elaborated(work / "check") == inventory, (name, "model inventory"))
    text = run(work, "vvp", "check")
    (work / (name + ".trace")).write_text(text)
    lines = iter(text.splitlines())
    traces = {bank: dict(edges=[], sampled_edges=[], latency=1, depth=256, width=16,
                         accepted=[], observed=[]) for bank in probes}
    at_reset = 0
    for cycle, row in enumerate(rows, 1):
        for bank, (block, _) in probes.items():
            trace = traces[bank]
            trace["edges"].append(2 * cycle)
            logical = accepted(row, block[0])
            if logical:
                trace["accepted"].append([2 * cycle, *logical])
            physical = check_pins(row, cycle, block, next(lines))
            trace["sampled_edges"].append(2 * cycle)
            if physical:
                trace["observed"].append([2 * cycle, *physical])
                at_reset += row["inputs"]["rst"]
        for phase in ("before", "after"):
            if row[phase]:
                actual = next(lines)
                expected = phase + " " + pack(OUTPUTS, row[phase])
                require(actual == expected, (name, cycle, actual, expected))
    require(not list(lines) and not rows[-1]["before"]["grant"], "incomplete trace")
    return traces, at_reset


def exercise(work, compiler, policy):
    work.mkdir()
    parallel = policy == "parallel"
    rows, stats = samples(parallel)
    io = prepare(work, rows)
    blocks = {f"bank_{w}_{r}": (w if parallel else None, r)
              for w in range(2 if parallel else 1) for r in range(2)}
    run(work, compiler, "memory", "generate", HERE / (policy + ".toml"), "--out", "generated")
    source = "generated/capture.xum"
    inventory = json.loads(run(work, compiler, "memory", source))
    require({b["path"] for b in inventory["banks"]} == {"capture." + k for k in blocks}, inventory)
    trace = run(work, compiler, source, "--events", "events.jsonl").splitlines()
    events = 2 * len(rows)
    complete = dict(status="ok", events=events, checked=events - 1, engine="interpreter")
    require(len(trace) == events + 1 and json.loads(trace[-1]) == complete, "Xumi events")

    report = json.loads(run(work, compiler, "mapping", source, "--target", HERE / "hx8k.toml",
                            "--require", "ram", "--yosys", which("yosys"), "--abc", which("yosys-abc"),
                            "--out", "delivery"))
    require(set(report["matches"]["ram"]) == {k + ".0.0" for k in blocks}, report["matches"])
    for name in ("mapped.json", "mapped.v"):
        (work / name).symlink_to("delivery/" + name)
    mapped = count(cells(work / "mapped.json", "capture"))
    require(mapped["SB_RAM40_4K"] == len(blocks), mapped)
    simulate(work, "mapped", "capture", dict(mapped, capture=1), rows)
    placed = route(work)
    routed = count(placed)
    require(routed["ICESTORM_RAM"] == len(blocks) and routed["SB_IO"] == io, routed)
    simulate(work, "routed", "top", dict(routed, top=1, SB_RAM40_4K=len(blocks)), rows)
    sites = {k: placed[k + ".0.0_RAM"]["attributes"]["NEXTPNR_BEL"] for k in blocks}
    probes = {k: (blocks[k], tile) for k, tile in zip(blocks, unpack(work, sites.values()), strict=True)}
    traces, at_reset = simulate(work, "chip", "Chip", {"SB_RAM40_4K": len(blocks)}, rows, probes)
    chip = dict(observations=2 * len(rows) - 1, at_reset=at_reset, **replay_writes(work, compiler, traces))
    require(sum(chip["writes"].values()) == 2 * (stats["writes_0"] + stats["writes_1"])
            and sum(chip["bits"].values()) == 16 * stats["bytes"], chip)
    return dict(counts=stats, mapped=mapped, routed=routed, sites=sites, chip=chip, **timing(work))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    root = args.out.resolve()
    root.mkdir(parents=True)
    results = {}
    for name in ("arbitrate", "parallel"):
        results[name] = exercise(root / name, args.compiler.resolve(strict=True), name)
        print(name, results[name]["counts"], results[name]["chip"], flush=True)
    (root / "results.json").write_text(json.dumps(results, indent=2, sort_keys=True) + "\n")
