"""Audit the actual HX8K global clock and bound same-edge setup, not insertion delay."""
from argparse import ArgumentParser
from copy import deepcopy
from fractions import Fraction
import json
import os
from pathlib import Path
import re

from experiments.evidence_output import new_report, save_report
from experiments.fabric import audit_timing
from experiments.stage175.native.verify import CHIPDB, pad_modes, pad_tables, require
from experiments.stage187.ice.decode import positions, tiles
from . import ice
from .ice_setup import budgets, skew_budget

# FPGA-DS-02029-4.3, table 4.26. The skew limit is not a propagation arc.
MAX_HZ, WIDTH_PS, SKEW_PS = 275_000_000, 880, 300
# CT256 column G, Pinout HX8K 3.1, in vendor GBIN order, not chipdb order.
BALLS = ("F7", "C8", "H16", "H11", "K9", "R9", "J3", "G1")
NETWORKS = (7, 2, 5, 0, 3, 6, 1, 4)
PAD = "J3"


def coordinates(tokens):
    return [tuple(map(int, re.fullmatch(r"B(\d+)\[(\d+)\]", token).groups())) for token in tokens]


def clock_db():
    text = (CHIPDB / "chipdb-8k.txt").read_text(encoding="ascii")
    header, nets = text.split("\n.net 0\n", 1)

    def table(name):
        section = header.split("\n."+name+"\n")[1].split("\n\n")[0]
        return [line.split() for line in section.splitlines()]

    pads, _, _, _ = pad_tables("hx8k", "ct256")
    numbers = {(x, y, z): int(number) for x, y, z, number in table("gbufpin")}
    require(tuple(numbers[pads[ball]] for ball in BALLS) == NETWORKS, "HX8K global pin map")
    select = numbers[pads[PAD]]
    extra = {name: tuple(map(int, xyz)) for name, *xyz in table("extra_bits")}
    require(extra[f"padin_glb_netwk.{select}"] == (0, 871, 270), "clock pad bit")
    column = {(x, y): (u, v) for u, v, x, y in (map(int, row) for row in table("colbuf"))}
    fields = {name: coordinates(bits) for name, *bits in table("logic_tile_bits 54 16")}
    require(fields["NegClk"] == [(0, 0)] and fields[f"ColBufCtrl.glb_netwk_{select}"] == [(8, 7)],
            "clock mode and column gate coordinates")
    # Resolve the conductor by tile aliases, never by assuming wire ID = GBUF number.
    trunk, = re.findall(r"^\.net (\d+)\n0 1 glb_netwk_"+str(select)+r"$", nets, re.M)
    wire = int(trunk)
    clocks = {(int(x), int(y)): int(n) for n, x, y in re.findall(
        r"^\.net (\d+)\n(\d+) (\d+) lutff_global/clk$", nets, re.M)}
    require(len(clocks) == 960, "HX8K clock wire inventory")
    muxes = {}
    for entry in re.finditer(
            r"^\.buffer (\d+) (\d+) (\d+) (B[^\n]+)\n((?:[01]+ \d+\n)+)", nets, re.M):
        x, y, dest, bits, block = entry.groups()
        xy = int(x), int(y)
        if clocks.get(xy) != int(dest):
            continue
        choices = {code: int(n) for code, n in (row.split() for row in block.splitlines())}
        require(xy not in muxes and choices.get("00110") == wire and choices.get("11100") == 7
                and bits == "B2[0] B2[1] B2[2] B3[0] B3[2]",
                "clock mux declaration")
        muxes[xy] = coordinates(bits.split()), choices
    require(muxes.keys() == clocks.keys(), "missing HX8K clock mux")
    return wire, column, clocks, muxes


def pulse(high, low):
    exceeded = []
    if MAX_HZ * (high + low) < 10**12:
        exceeded.append("frequency")
    for label, width in (("high", high), ("low", low)):
        if width < WIDTH_PS:
            exceeded.append(label)
    return exceeded


def waveform(report):
    clock, = report["constraints"]["clocks"]
    period = Fraction(clock["period_ns"]) * 1000
    high = (Fraction(clock["fall_ns"]) - Fraction(clock["rise_ns"])) * 1000
    low = period - high
    hz = Fraction(clock["frequency_hz"])
    require(clock["port"] == "clk" and hz == 10_000_000 and hz * period == 10**12
            and high == low == 50_000 and not pulse(high, low), "clock constraint")
    return dict(hz=int(hz), high_ps=int(high), low_ps=int(low),
                high_margin_ps=int(high)-WIDTH_PS, low_margin_ps=int(low)-WIDTH_PS)


def inspect_clock(asc, raw, pins, db):
    # Placement and solver output are deliberately unavailable here.
    wire, columns, clocks, muxes = db
    outputs = {"ready", "pending", "tag", "total"}
    expected = {pad: "output" if name.split("[")[0] in outputs else "input" for name, pad in pins.items()}
    require(pins["clk"] == PAD and len(expected) == 10 and
            pad_modes(asc, "hx8k", "ct256", expected) == [PAD], "dedicated input")
    blocks = tiles(asc)
    decoded = positions(asc, raw, PAD)
    require(len(decoded["registers"]) == 4 and decoded["address_support"] == [[0]] * 4
            and not decoded["carry"], "FF inputs")
    receivers = {}
    for x, y, z in decoded["registers"]:
        tile = x, y
        bits, choices = muxes[tile]
        code = "".join(blocks[tile][r][c] for r, c in bits)
        require(choices.get(code) == wire, ("clock mux", tile, code))
        column = columns[tile]
        require(blocks[column][8][7] == "1", ("column gate", column))
        receivers[f"X{x}Y{y}/dff{z}"] = dict(wire=clocks[tile], column=column, code=code)
    return receivers


def crosscheck(report, cells, sites, receivers, wire):
    timing = report["timing_analysis"]
    root, = [i for i, cell in enumerate(cells) if cell["kind"] == "clock"]
    require(sites[root]["pad"] == PAD and sites[root]["pins"]["O"] == wire, "physical clock driver")
    rows = [row for row in timing["paths"] if row["class"] == "clock"]
    registers = {i for i, c in enumerate(cells) if c["kind"] == "dff"}
    require({p["to"] for p in rows} == registers and len(rows) == 4, "clock path count")
    for path in rows:
        index = path["to"]
        site = sites[index]
        observed = receivers[site["name"]]
        ordinal, = path["routes"]
        routed = timing["routes"][ordinal]
        require(path["from"] == root and path["capture_rising"] and path["capture"] == "clk" and
                path["to_pin"] == "CLK" and path["delay_ps"] is None and path["slack_ps"] is None and
                routed["wire"] == observed["wire"] == site["pins"]["CLK"] and
                (routed["from"], routed["to"], routed["to_pin"], routed["delay_ps"], routed["switches"])
                == (root, index, "CLK", 309, 1), ("clock binding", site["name"]))
        observed.update(cell=index, register=cells[index]["name"])


def reject(label, function, *args):
    try:
        function(*args)
    except ValueError as error:
        require(label in str(error), (label, str(error)))
        return str(error)
    raise ValueError("missed "+label)


def faults(asc, raw, pins, db, receivers, cells, report, library):
    # Faults apply to a disposable copy of the independently unpacked image.
    def flip(kind, x, y, *bits):
        beginning = asc.index(f".{kind}_tile {x} {y}\n")
        start = asc.index("\n", beginning) + 1
        data = bytearray(asc, "ascii")
        for row, col in bits:
            address = start + row * (55 if kind == "logic" else 19) + col
            require(data[address] in b"01", "bad mutation")
            data[address] ^= 1
        return data.decode("ascii")

    site, receiver = next(iter(receivers.items()))
    x, y, _ = map(int, re.fullmatch(r"X(\d+)Y(\d+)/dff(\d+)", site).groups())
    missing = asc.replace(".extra_bit 0 871 270\n", "")
    samples = [
        ("dedicated input", missing),
        # Replace 00110 by 11100, selecting IceStorm network 6 instead of 1.
        ("clock mux", flip("logic", x, y, (2, 0), (2, 1), (3, 0))),
        ("column gate", flip("logic", *receiver["column"], (8, 7))),
        ("wrong FF mode", flip("logic", x, y, (0, 0))),
        ("mode=", flip("io", 4, 33, (13, 16))),  # A1, ordinary input
    ]
    rejected = [reject(reason, inspect_clock, bad, raw, pins, db) for reason, bad in samples]
    rejected.append(reject("dedicated input", inspect_clock, asc, raw, dict(pins, clk="A1", rst=PAD), db))
    for reason in ("same_clock endpoints", "same_clock edge", "route delay", "critical witness", "ideal slack"):
        bad = deepcopy(report)
        timing = bad["timing_analysis"]
        path = next(p for p in timing["paths"] if p["class"] == "same_clock" and len(p["routes"]) > 1)
        if reason == "same_clock endpoints":
            timing["paths"].remove(path)
        elif reason == "same_clock edge":
            path["launch"] = "unrelated"
        elif reason == "route delay":
            timing["routes"][path["routes"][0]]["delay_ps"] = None
        elif reason == "critical witness":
            path["routes"].reverse()
        else:
            path["slack_ps"] = "0"
        rejected.append(reject(reason, budgets, cells, bad, library, 100_000, SKEW_PS))
    restored = inspect_clock(asc, raw, pins, db)
    require(restored.keys() == receivers.keys() and all(
        rows.items() <= receivers[key].items() for key, rows in restored.items()), "clock recovery")
    return rejected


def main():
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("data", type=Path)
    cli.add_argument("systems", type=Path)
    cli.add_argument("out", type=new_report)
    args = cli.parse_args()
    folder = args.data / "hx8k-ct256"
    device = audit_timing.read(folder / "device.json")
    library = ice.build(device)
    db = clock_db()
    summary = audit_timing.read(args.systems / "summary.json")
    cases = [f"{top}-2/{seed}/{variant}" for top in ("toll", "alarm") for seed in (1, 7, 41)
             for variant in (("default", "hand", "recovered") if seed == 1 else ("default", "hand"))]
    layouts = {key: audit_timing.read(args.systems / key / "chip/layout.json") for key in cases}
    edges = audit_timing.selected_switches(folder / "switches.bin", layouts.values(), device)
    runs = {}
    result = dict(revision=os.environ["GITHUB_SHA"], part="hx8k", package="ct256", pad=PAD,
                  vendor_gbin_to_network=dict(zip(BALLS, NETWORKS)), clock_wire=db[0],
                  limits=dict(hz=MAX_HZ, width_ps=WIDTH_PS, skew_ps=SKEW_PS),
                  clock_segments_ps=ice.clock_segments("hx8k"), runs=runs,
                  signoff="incomplete", board="not_run", hold="not_run", pio_registers=0)
    half = Fraction(10**12, 2 * 275_000_000)
    fast = Fraction(10**12, 2 * 275_000_001)
    require(pulse(half, half) == [] and pulse(fast, fast) == ["frequency"] and
            pulse(879, 99121) == ["high"] and pulse(99121, 879) == ["low"]
            and pulse(880, 99120) == pulse(99120, 880) == [], "pulse limits")
    require(skew_budget(10_000, 9701, SKEW_PS) == -1, "skew budget")
    result["boundary"] = dict(over_hz=pulse(fast, fast), short_high=pulse(879, 99121),
                              short_low=pulse(99121, 879), tight_ps=skew_budget(10_000, 9701, SKEW_PS))
    for key in cases:
        root = args.systems / key
        check = summary["cases"][key]
        require(check["status"] == "replayed" and check["graph"]["readback_sites"] == "checked", key)
        pins = audit_timing.read(root / "input/pins.json")["pins"]
        require(pins["rst"] == "A1", "ordinary A1 input")
        asc = (root / "replay/recovered.asc").read_text()
        raw = (root / "replay/raw.v").read_text()
        require((root / "replay/image.bit").read_bytes() == (root / "chip/image.bit").read_bytes(), key)
        receivers = inspect_clock(asc, raw, pins, db)
        report = audit_timing.read(root / "chip/report.json")
        require(report["pins"] == pins and report["image_sha256"] == check["graph"]["image_sha256"]
                and report["timing_analysis"]["signoff"] == "not_verified", key)
        cells = audit_timing.read(root / "chip/circuit.json")["cells"]
        layout = layouts[key]
        sites = [device["sites"][i] for i in layout["sites"]]
        drivers = {net: (i, p) for i, c in enumerate(cells) for p, net in c["outputs"].items()}
        wires = audit_timing.routes(cells, sites, layout, edges, drivers)
        arcs = audit_timing.cell_arcs(cells, device["timing"]["cells"])
        audit_timing.verify_rows(report["timing_analysis"], wires, arcs, False)
        crosscheck(report, cells, sites, receivers, db[0])
        wave = waveform(report)
        if not runs:
            result["rejected"] = faults(asc, raw, pins, db, receivers, cells, report, library)
        setup = budgets(cells, report, library, 100_000, SKEW_PS)
        runs[key] = dict(receivers=receivers, waveform=wave, setup=setup,
                         worst_ps=min(row["budgeted_ps"] for row in setup),
                         image=report["image_sha256"], missing_clock_paths=len(receivers))
        if key.endswith("/recovered"):
            require(runs[key] == runs[key.removesuffix("recovered")+"default"], "restored timing")
    save_report(args.out, json.dumps(result, indent=2)+"\n")
    print(f"HX8K: {len(runs)} images, 56 clock receivers, 56 same-edge budgets; signoff incomplete")


if __name__ == "__main__":
    main()
