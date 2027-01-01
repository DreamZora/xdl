"""A current ticket stays pending while its predecessor posts a charge."""
from pathlib import Path
import shutil

from experiments.evidence_output import new_report, save_report
from experiments.stage175.native import layout, verify
from experiments.stage175.native.verify import require
from experiments.stage181.native import check as gm
from experiments.stage195.systems import oracle
from .driver import Edit, read, save
from .lanes import replace

SOURCE = Path(__file__).resolve().parents[2] / "stage195/systems"
STALE = {
    "price": "cycle=5 clk=1 want=11010 got=11011",
    "load": "cycle=5 clk=1 want=11011 got=11111",
    "repin": "cycle=2 clk=1 want=01100 got=01001",
}


def jobs():
    def item(name, reason="", period=100_000, opt=False):
        flags = ("--solver", "branch")
        if opt:
            flags += ("--opt", "timing-3")
        return Edit(name, "xumi.toml", flags, reason, period_ps=period,
                    reject="no early/late timing scenarios" if opt else "",
                    checkpoint=name == "original")

    return [
        item("original", "initial"), item("price"), item("load", "branch"),
        item("repin", "pins"), item("tight", "timing", 50_000),
        item("incomplete", period=50_000, opt=True),
        item("recovered", "unchanged", 50_000), item("restored", "pins"),
    ]


def parameters(name):
    new_price = name not in ("original", "restored")
    load = new_price and name != "price"
    return new_price, load, load and name != "load"


def stage(edit, folder, device):
    shutil.copytree(SOURCE / "toll", folder)
    part = device.name.split("-")[0]
    board = read(SOURCE / f"{part}.json")
    new_price, load, repin = parameters(edit.name)
    if new_price:
        replace(folder / "fare.xum", "express ? 2 : 1", "express ? 3 : 1")
    if load:
        replace(folder / "toll.xum", "drive tag = box.tag", "drive tag = box.pending")
    if repin:
        pins = board["pins"]
        pins["tag"], pins["total[0]"] = pins["total[0]"], pins["tag"]
    save(folder / "pins.json", board)
    if edit.period_ps == 50_000:
        replace(folder / "window.xumt", "100ns", "50ns")


def journal(new_price, load):
    # Reuse admission and service events only. Price and the externally
    # observed tag do not influence the queue or which receipt is posted.
    events = oracle.journal("toll", 2)
    total = 0

    def observe(record):
        if record is not None:
            record[-1] = total
            if load:
                record[2] = record[1]

    for event in events:
        observe(event["before"])
        effect = event["effect"]
        if event["pins"][0]:
            total = 0
        if "charged" in effect:
            if new_price and effect["charged"] == 2:
                effect["charged"] = 3
            total = (total + effect["charged"]) % 4
        observe(event["after"])
    require(len(events) == 187 and total == (0 if new_price else 3), events[-1])
    return events


def replay(row, device, edit, *, stale=False):
    name = edit.name
    new_price, load, _ = parameters(name)
    if stale:
        new_price = name != "price"
        load = name == "repin"
    events = journal(new_price, load)
    tag = "old-reference" if stale else "reference"
    script = row / f"{tag}.v"
    bench = oracle.bench("toll", events)
    if edit.period_ps == 50_000:
        bench = bench.replace("#25", "#12.5")
    save_report(new_report(script), bench)
    reject = STALE[name] if stale else None
    part, package = device.name.split("-")
    pads = (SOURCE / f"{part}.json" if stale and name == "repin" else row / "input/pins.json")
    image = row / "chip/image.bit"
    out = row / tag
    if part == "hx8k":
        out.mkdir()
        pins = read(pads)["pins"]
        decoded = verify.decode(out, image, part, package, pins, "toll",
                                {"ready", "pending", "tag", "total"})
        require(len(decoded["dff"]) == 4 and decoded["clock_pads"] == [pins["clk"]], decoded)
        shutil.copyfile(script, out / "bench.v")
        verify.command(out, "iverilog", "-g2005", "-DNO_ICE40_DEFAULT_ASSIGNMENTS", "-s", "bench",
                       "-o", "sim.vvp", "chip.v", "bench.v", "cells_sim.v")
        text = verify.command(out, "vvp", "-N", "sim.vvp", fail=stale)
        save_report(new_report(out / "replay.log"), text)
    else:
        decoded = gm.decode(image, pads, "toll", script, out, reject=reject)
        require(decoded["clock"] == "clk" and decoded["counts"]["dff"] == 4, decoded)
        text = decoded["log"]
    if stale:
        require(reject in text and "PASS " not in text, (reject, text))
        return reject
    summary = oracle.totals(events)
    require(f"PASS cycles=187 total={summary['final'][-1]}" in text.splitlines(), text)
    # Only after the independent pin replay may we consult the physical map.
    if part == "hx8k":
        graph = layout.audit(device, row / "chip", part, package, pins, 1, decoded)
    else:
        graph = gm.audit(device, image, pads, 1, decoded)
    save(row / "ledger.json", events)
    if name in STALE:
        summary["old_reference"] = replay(row, device, edit, stale=True)
    return dict(summary, graph=graph)
