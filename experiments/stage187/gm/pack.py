"""Add a physical tree alternative at every CPE of the Peppercorn 1.15 pack."""

from argparse import ArgumentParser
from mmap import ACCESS_READ, mmap
from pathlib import Path
from struct import Struct
from tempfile import TemporaryDirectory
import json
import shutil
import sys


TREE = "table_tree:2,2"
HOLD = "ram_hold_2048x10"
EXPLICIT_HOLD = HOLD + ":we-high:mask-high"


def input_wires(path, addresses):
    """Find IM outputs by physical selector address, never by wire numbering."""
    destinations = {}
    header = Struct("<4I")
    write = Struct("<I")
    with path.open("rb") as stream, mmap(stream.fileno(), 0, access=ACCESS_READ) as raw:
        position = 0
        while position < len(raw):
            _, dest, _, count = header.unpack_from(raw, position)
            position += header.size
            if count == 3:
                address = write.unpack_from(raw, position)[0] >> 1
                if address in addresses and destinations.setdefault(address, dest) != dest:
                    raise ValueError(f"IM selector {address} drives multiple wires")
            position += count * write.size
        if position != len(raw):
            raise ValueError("truncated switch configuration")
    if destinations.keys() != addresses:
        raise ValueError(f"missing IM selector {min(addresses - destinations.keys())}")
    return destinations


def trees(sites, graph):
    import die
    from experiments.fabric.gm.layout import field, tile
    from experiments.fabric.gm.switches import _address

    # Retain the original grid, output and exclusive occupancy. The IM
    # selectors for the second leaf already exist in the complete switch graph.
    by_location = {}
    addresses = set()
    for site in sites:
        if site["kind"] != "lut":
            continue
        x, y = site["x"], site["y"]
        info = die.get_tile_info(0, x, y)
        base = tile(x, y) + 80 * (info.prim_index - 1)
        first = (site["params"][0][0] >> 1) - base
        if first not in (0, 8) or (x, y) in by_location:
            raise ValueError(f"unexpected logic half at {x},{y}")
        upper = first == 0
        start = 1 if upper else 5
        im = [_address(info, f"IM.P{i:02}") for i in range(start, start + 4)]
        addresses.update(im)
        by_location[x, y] = site, base, upper, im
    if len(by_location) != 160 * 128 or len(addresses) != 4 * len(by_location):
        raise ValueError("incomplete CPE grid or overlapping IM selectors")
    wires = input_wires(graph, addresses)
    for (x, y), (site, base, upper, im) in by_location.items():
        pins = {f"I{i}": wires[address] for i, address in enumerate(im)}
        pins["O"] = site["pins"]["O"]
        if not site["pins"].items() <= pins.items():
            raise ValueError(f"original pin disagreement at {x},{y}")
        # Upper: L00/L01 -> L10. Lower: L02/L03 -> L11 -> L20 (pass L11).
        tables = (0, 4, 16) if upper else (8, 12, 20)
        writes = field(base + 32, 7, 0)  # C_I1..4 = fabric, C_FUNCTION = normal
        writes += field(base + (61 if upper else 59), 2, 3)  # select COMBOUT
        if not upper:
            writes += field(base + 24, 4, 0xC)
        suffix = "U" if upper else "L"
        yield {
            "name": f"X{x}Y{y}/CPE_TREE_{suffix}", "kind": TREE, "x": x, "y": y,
            "resources": site["resources"], "pins": pins, "writes": writes,
            "params": [field(base + offset + i, 1, 1) for offset in tables for i in range(4)],
        }


def tree_timing(delays):
    # Same worst_spd bound across the two possible halves as the original
    # two-input mode. A missing path on either half stays missing.
    comb = {}
    for i in range(4):
        arcs = [delays.get(f"_ARBLUT_IN{1+i}_OUT2"), delays.get(f"_ARBLUT_IN{5+i}_OUT1")]
        if all(a is not None and a.rise.min != 123456 and min(a.rise.max, a.fall.max) > 0
               for a in arcs):
            comb[f"I{i}"] = {"O": max(max(a.rise.max, a.fall.max) for a in arcs)}
    return {"comb": comb}


def sampled_sites(sites):
    """Release the passthrough LUT rows but preserve the paired FF controls."""
    logic = {(s["x"], s["y"]): s for s in sites if s["kind"] == "lut"}
    for ff in sites:
        if ff["kind"] != "dff":
            continue
        lut = logic.pop((ff["x"], ff["y"]))
        pins = dict(lut["pins"])
        if (lut["resources"] != ff["resources"] or ff["pins"]["D"] != pins["I0"]
                or ff["pins"]["Q"] != pins.pop("O")):
            raise ValueError(f"not the same half: {ff['name']}")
        pins.update(CLK=ff["pins"]["CLK"], Q=ff["pins"]["Q"])
        # LUT2 INIT is 1010 in passthrough mode. No other configuration
        # bit may be released: in particular DIN2 must still select COMBOUT2.
        init = {write >> 1: i % 2 for i, (write,) in enumerate(lut["params"])}
        settings = {word >> 1: word & 1 for word in ff["writes"]}
        if len(init) != 4 or not init.items() <= settings.items():
            raise ValueError(f"missing identity LUT: {ff['name']}")
        yield dict(ff, name=ff["name"].replace("/CPE_FF_", "/CPE_SAMPLE_"),
                   kind="registered_table", params=lut["params"], pins=pins,
                   writes=[w for w in ff["writes"] if w >> 1 not in init])
    if logic:
        raise ValueError("missing register half")


def sampled_timing(delays, ff):
    # The first LUT on either half feeds D through the same bypass as
    # a standalone register. The second input has a distinct internal arc.
    setup = {}
    limit = delays["del_Setup_D_L"].rise.max
    for i in range(2):
        upper = delays[f"_SEQ_IN{1+i}_FF2_D"]
        lower = delays[f"_SEQ_IN{5+i}_FF1_D"]
        bounds = [v for arc in (upper, lower) for v in (arc.rise.max, arc.fall.max)]
        if 123456 in bounds or min(bounds) <= 0 or limit == 123456:
            raise ValueError(f"missing sampled LUT input delay I{i}")
        setup[f"I{i}"] = max(bounds) + limit
    if setup["I0"] != ff["setup"]["D"]:
        raise ValueError("inconsistent first-input path")
    return dict(setup=setup, tcq=ff["tcq"])


def migrate_ram(sites, timing):
    # The original A0 port has an active-high write and ten active-high
    # masks. Schema 2 matches both polarities explicitly, including timing.
    banks = [site for site in sites if site["kind"] == HOLD]
    if len(banks) != 32 or EXPLICIT_HOLD in timing:
        raise ValueError("expected 32 legacy RAM sites and their timing model")
    for site in banks:
        site["kind"] = EXPLICIT_HOLD
    timing[EXPLICIT_HOLD] = timing.pop(HOLD)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, required=True, help="trusted Peppercorn checkout")
    parser.add_argument("--base", type=Path, required=True, help="unmodified CCGM1A1 data directory")
    parser.add_argument("--out", type=Path, required=True, help="new package directory")
    parser.add_argument("--sampled", action="store_true", help="also expose registered LUT2 sites")
    args = parser.parse_args()
    if args.out.exists():
        parser.error("output directory already exists")
    root = args.database.resolve(strict=True)
    sys.path.insert(0, str(root / "gatemate"))
    import chip

    if chip.get_version() != 1.15 or not chip.check_dly_available():
        parser.error("expected Peppercorn 1.15 and worst_spd delay data")
    data = json.loads((args.base / "device.json").read_bytes())
    if (data["schema"], data["part"], data["package"], data["revision"]) != (
            1, "ccgm1a1", "fbga324", "peppercorn-1.15-worst_spd-composite-1"):
        parser.error("expected the original Peppercorn 1.15 composite pack")
    graph = args.base / "switches.bin"
    additions = list(trees(data["sites"], graph))
    data["sites"].extend(additions)
    timing = data["timing"]["cells"]
    delays = chip.get_timings("worst_spd")
    timing[TREE] = tree_timing(delays)
    migrate_ram(data["sites"], timing)
    data["schema"] = 2
    data["revision"] = "peppercorn-1.15-worst_spd-tree-2"
    if args.sampled:
        packed = list(sampled_sites(data["sites"]))
        if len(packed) != len(additions):
            raise ValueError("incomplete registered-table inventory")
        data["sites"].extend(packed)
        timing["registered_table"] = sampled_timing(delays, timing["dff"])
        data["revision"] = "peppercorn-1.15-worst_spd-tree-sampled-2"
    with TemporaryDirectory(dir=args.out.parent) as tmp:
        package = Path(tmp) / "data"
        package.mkdir()
        # switch graph and its original integrity binding stay together
        shutil.copyfile(graph, package / "switches.bin")
        with (package / "device.json").open("x", encoding="utf-8") as dest:
            json.dump(data, dest, separators=(",", ":"))
            dest.write("\n")
        package.rename(args.out)
    print(json.dumps(dict(revision=data["revision"], trees=len(additions), wires=data["wires"],
                          timing=data["timing"]["cells"][TREE])))


if __name__ == "__main__":
    main()
